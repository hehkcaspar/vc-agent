"""
Semantic Scholar API client.

Authenticated tier (with API key): 1 request per second across all endpoints.
Free tier (no key): 100 requests / 5 min.
Docs: https://api.semanticscholar.org/api-docs/
"""

import asyncio
import logging
import math
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger(__name__)
# Uvicorn's production logger has an INFO handler; the root logger may not.
request_logger = logging.getLogger("uvicorn.error")

_BASE = "https://api.semanticscholar.org/graph/v1"
_TIMEOUT = 30.0


def _retry_after_seconds(value: str | None) -> float:
    """Parse Retry-After's seconds or HTTP-date form, ignoring invalid values."""
    if not value:
        return 0.0
    try:
        seconds = float(value)
        return max(0.0, seconds) if math.isfinite(seconds) else 0.0
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            return max(0.0, (date - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return 0.0


class SemanticScholarService:
    # Shared across every service instance in the single production worker.
    _next_allowed: float = 0.0
    _last_started: float | None = None
    _lock: asyncio.Lock | None = None

    def __init__(self, api_key: str = ""):
        self.headers: dict[str, str] = {}
        self._min_interval = 1.1  # 1 req/sec with small margin
        if api_key:
            self.headers["x-api-key"] = api_key

    async def _get_with_retry(
        self, client: httpx.AsyncClient, url: str, params: dict, max_retries: int = 3,
    ) -> httpx.Response:
        """Serialize all requests and share rate-limit cooldowns across callers."""
        cls = SemanticScholarService
        if cls._lock is None:
            cls._lock = asyncio.Lock()
        path = urlsplit(url).path
        endpoint = (
            "author_papers" if path.endswith("/papers") else
            "author_search" if path.endswith("/author/search") else
            "paper_search" if path.endswith("/paper/search") else "author_details"
        )
        for attempt in range(max_retries):
            async with cls._lock:
                delay = cls._next_allowed - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
                started = time.monotonic()
                gap = None if cls._last_started is None else started - cls._last_started
                cls._last_started = started
                try:
                    r = await client.get(url, params=params)
                finally:
                    # Waiting after the response prevents network latency from
                    # bringing two server-side arrivals closer than 1 second.
                    cls._next_allowed = time.monotonic() + self._min_interval
                if r.status_code == 429:
                    cooldown = max(
                        self._min_interval,
                        2.0 * (2 ** attempt),
                        _retry_after_seconds(r.headers.get("Retry-After")),
                    )
                    cls._next_allowed = max(cls._next_allowed, time.monotonic() + cooldown)
                    logger.warning(
                        "Semantic Scholar response endpoint=%s status=429 start_gap_s=%s cooldown_s=%.2f attempt=%d",
                        endpoint, "first" if gap is None else f"{gap:.3f}", cooldown, attempt + 1,
                    )
                else:
                    request_logger.info(
                        "Semantic Scholar response endpoint=%s status=%d start_gap_s=%s",
                        endpoint, r.status_code, "first" if gap is None else f"{gap:.3f}",
                    )
            if r.status_code != 429:
                r.raise_for_status()
                return r
        r.raise_for_status()  # raise the last 429
        return r  # unreachable

    # ── Author search ──────────────────────────────────────────

    async def search_author(
        self,
        name: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Search for authors by name.  Returns a list of candidate dicts."""
        fields = "name,affiliations,paperCount,citationCount,hIndex"
        params = {"query": name, "fields": fields, "limit": limit}

        async with httpx.AsyncClient(timeout=_TIMEOUT, headers=self.headers) as c:
            try:
                r = await self._get_with_retry(c, f"{_BASE}/author/search", params)
                return [
                    {
                        "id": a.get("authorId"),
                        "name": a.get("name"),
                        "affiliations": a.get("affiliations", []),
                        "paper_count": a.get("paperCount", 0),
                        "citation_count": a.get("citationCount", 0),
                        "h_index": a.get("hIndex"),
                    }
                    for a in r.json().get("data", [])
                ]
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 429:
                    logger.warning("Semantic Scholar rate limit hit")
                else:
                    logger.error("Semantic Scholar author search error: %s", e)
                return []
            except Exception as e:
                logger.error("Semantic Scholar author search failed: %s", e)
                return []

    # ── Author details ─────────────────────────────────────────

    async def get_author_details(self, author_id: str) -> Optional[dict[str, Any]]:
        fields = "name,affiliations,homepage,paperCount,citationCount,hIndex"
        async with httpx.AsyncClient(timeout=_TIMEOUT, headers=self.headers) as c:
            try:
                r = await self._get_with_retry(c, f"{_BASE}/author/{author_id}", {"fields": fields})
                d = r.json()
                return {
                    "id": d.get("authorId"),
                    "name": d.get("name"),
                    "affiliations": d.get("affiliations", []),
                    "homepage": d.get("homepage"),
                    "paper_count": d.get("paperCount", 0),
                    "citation_count": d.get("citationCount", 0),
                    "h_index": d.get("hIndex"),
                }
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 404:
                    logger.debug("SS author %s not found (404)", author_id)
                else:
                    logger.warning("SS get author %s failed: %s", author_id, e)
                return None
            except Exception as e:
                logger.warning("SS get author %s failed: %s", author_id, e)
                return None

    # ── Author papers ──────────────────────────────────────────

    async def get_author_papers(
        self,
        author_id: str,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        fields = (
            "title,authors,year,citationCount,influentialCitationCount,"
            "journal,venue,fieldsOfStudy,s2FieldsOfStudy,"
            "publicationTypes,publicationDate,externalIds"
        )
        papers: list[dict[str, Any]] = []
        offset = 0
        batch_size = min(100, limit)

        async with httpx.AsyncClient(timeout=_TIMEOUT, headers=self.headers) as c:
            while len(papers) < limit:
                params = {
                    "fields": fields,
                    "limit": batch_size,
                    "offset": offset,
                }
                try:
                    r = await self._get_with_retry(c, f"{_BASE}/author/{author_id}/papers", params)
                    batch = r.json().get("data", [])
                    if not batch:
                        break

                    for p in batch:
                        # Preserve authorId alongside name for author-position analysis
                        authors_raw = p.get("authors", [])
                        authors = [
                            {"name": a.get("name"), "authorId": a.get("authorId")}
                            for a in authors_raw
                            if a.get("name")
                        ]

                        papers.append({
                            "id": p.get("paperId"),
                            "title": p.get("title"),
                            "authors": authors,
                            "year": p.get("year"),
                            "citations": p.get("citationCount", 0),
                            "influential_citations": p.get("influentialCitationCount", 0),
                            "journal": (
                                p.get("journal", {}).get("name")
                                if p.get("journal")
                                else None
                            ),
                            "venue": p.get("venue"),
                            "fields": p.get("fieldsOfStudy", []),
                            "s2_fields": p.get("s2FieldsOfStudy", []),
                            "publication_types": p.get("publicationTypes", []),
                            "publication_date": p.get("publicationDate"),
                            "external_ids": p.get("externalIds", {}),
                        })

                    offset += len(batch)
                    if len(batch) < batch_size:
                        break
                except Exception as e:
                    logger.error("Semantic Scholar get papers failed: %s", e)
                    raise

        return papers[:limit]

    # ── Paper search ───────────────────────────────────────────

    async def search_papers(
        self,
        query: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Search for papers by title/keywords.  Returns a list of paper dicts."""
        fields = "title,authors,year,citationCount"
        params = {"query": query, "fields": fields, "limit": min(limit, 100)}

        async with httpx.AsyncClient(timeout=_TIMEOUT, headers=self.headers) as c:
            try:
                r = await self._get_with_retry(c, f"{_BASE}/paper/search", params)
                results = []
                for p in r.json().get("data", []):
                    authors_raw = p.get("authors", [])
                    results.append({
                        "id": p.get("paperId"),
                        "title": p.get("title"),
                        "year": p.get("year"),
                        "citations": p.get("citationCount", 0),
                        "authors": [
                            {"name": a.get("name"), "authorId": a.get("authorId")}
                            for a in authors_raw if a.get("name")
                        ],
                    })
                return results
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 429:
                    logger.warning("Semantic Scholar rate limit hit (paper search)")
                else:
                    logger.error("Semantic Scholar paper search error: %s", e)
                return []
            except Exception as e:
                logger.error("Semantic Scholar paper search failed: %s", e)
                return []
