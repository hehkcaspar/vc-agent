"""Regression checks for the shared Semantic Scholar request budget."""

import asyncio
import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest

from app.services.academic.semantic_scholar import (
    SemanticScholarService,
    _retry_after_seconds,
)


@pytest.fixture(autouse=True)
def reset_limiter():
    SemanticScholarService._lock = None
    SemanticScholarService._next_allowed = 0.0
    SemanticScholarService._last_started = None
    yield
    SemanticScholarService._lock = None
    SemanticScholarService._next_allowed = 0.0
    SemanticScholarService._last_started = None


def test_concurrent_instances_share_spacing_and_429_cooldown():
    async def exercise():
        starts = []

        async def handler(request):
            starts.append(time.monotonic())
            if len(starts) == 1:
                return httpx.Response(429, headers={"Retry-After": "2.1"})
            return httpx.Response(200, json={"data": []})

        one, two = SemanticScholarService("test"), SemanticScholarService("test")
        one._min_interval = two._min_interval = 0.05
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            results = await asyncio.gather(
                one._get_with_retry(client, "https://example.com/author/search", {}),
                two._get_with_retry(client, "https://example.com/paper/search", {}),
            )
        assert [r.status_code for r in results] == [200, 200]
        assert len(starts) == 3
        # The second caller must respect the first caller's server cooldown.
        assert starts[1] - starts[0] >= 2.08
        assert starts[2] - starts[1] >= 0.045

    asyncio.run(exercise())


def test_response_completion_precedes_next_request_spacing():
    async def exercise():
        starts, completions = [], []

        async def handler(request):
            starts.append(time.monotonic())
            await asyncio.sleep(0.05)
            completions.append(time.monotonic())
            return httpx.Response(200)

        one, two = SemanticScholarService(), SemanticScholarService()
        one._min_interval = two._min_interval = 0.05
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await asyncio.gather(
                one._get_with_retry(client, "https://example.com/author/1", {}),
                two._get_with_retry(client, "https://example.com/author/2", {}),
            )
        assert starts[1] - completions[0] >= 0.045

    asyncio.run(exercise())


def test_retry_after_accepts_seconds_and_http_dates():
    assert _retry_after_seconds("3") == 3
    assert _retry_after_seconds("invalid") == 0
    assert _retry_after_seconds("inf") == 0
    future = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=10), usegmt=True)
    assert 8 <= _retry_after_seconds(future) <= 10


def test_failed_later_page_does_not_return_partial_papers(monkeypatch):
    async def exercise():
        requests = 0

        async def handler(request):
            nonlocal requests
            requests += 1
            if requests == 1:
                return httpx.Response(200, json={"data": [
                    {"paperId": str(i), "title": str(i), "authors": []}
                    for i in range(100)
                ]})
            return httpx.Response(403)

        original_client = httpx.AsyncClient
        monkeypatch.setattr(
            httpx, "AsyncClient",
            lambda **kwargs: original_client(transport=httpx.MockTransport(handler), **kwargs),
        )
        service = SemanticScholarService("test")
        service._min_interval = 0.001
        with pytest.raises(httpx.HTTPStatusError) as exc:
            await service.get_author_papers("123", limit=200)
        assert exc.value.response.status_code == 403
        assert requests == 2

    asyncio.run(exercise())


def test_source_failure_does_not_mark_fresh_or_rewrite_papers(monkeypatch):
    from app.services.academic.sources import semantic_scholar_papers as source

    snapshots = []

    class FailedService:
        def __init__(self, api_key):
            pass

        async def get_author_papers(self, author_id, limit):
            raise RuntimeError("upstream unavailable")

    async def record_snapshot(scholar_id, source_id, detail):
        snapshots.append(detail)
        return "snapshot"

    def reject_write(*args, **kwargs):
        raise AssertionError("failed fetch must not overwrite papers or metrics")

    monkeypatch.setattr(source, "_scholar_ss_id", lambda _: "123")
    monkeypatch.setattr(source, "SemanticScholarService", FailedService)
    monkeypatch.setattr(source, "record_snapshot", record_snapshot)
    monkeypatch.setattr(source, "write_json", reject_write)
    with pytest.raises(RuntimeError, match="upstream unavailable"):
        asyncio.run(source.run("scholar"))
    assert snapshots == []
