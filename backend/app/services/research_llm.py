"""Azure OpenAI structured outputs and consulted-source provenance."""

from collections.abc import Sequence
import json
import re
from typing import Any, TypeVar
from urllib.parse import quote_plus, urlsplit

from openai.types.responses import Response
from pydantic import BaseModel

from app.services.llm import LLMResponseError, ModelTier, ResponseOptions, open_llm
from app.services.responses_chat import response_text

T = TypeVar("T", bound=BaseModel)
URL_FIELDS = ("url", "source_url")
_ANCHOR_FIELDS = ("title", "name", "claim", "headline")
_SEARCH_OPTIONS: ResponseOptions = {
    "tools": [{"type": "web_search"}],
    "tool_choice": {"type": "web_search"},
    "include": ["web_search_call.action.sources"],
}


async def generate_structured(
    prompt_parts: Sequence[str],
    response_schema: type[T],
    *,
    tier: ModelTier = "reasoning",
    system_instruction: str | None = None,
) -> T:
    instructions = {"instructions": system_instruction} if system_instruction else {}
    async with open_llm() as client:
        response = await client.parse(
            "\n\n".join(part for part in prompt_parts if part), response_schema,
            tier=tier, **instructions,
        )
    result = response.output_parsed
    if result is None:
        raise LLMResponseError("Azure OpenAI returned no structured result.")
    return result


async def grounded_generate_text(
    prompt_parts: Sequence[str], *, tier: ModelTier = "reasoning"
) -> str:
    async with open_llm() as client:
        response = await client.create(
            "\n\n".join(part for part in prompt_parts if part), tier=tier, **_SEARCH_OPTIONS
        )
    _require_web_search(response)
    return response_text(response)


async def grounded_structured(
    prompt: str, schema: type[T], *, tier: ModelTier = "fast"
) -> tuple[T, list[str]]:
    async with open_llm() as client:
        response = await client.parse(prompt, schema, tier=tier, **_SEARCH_OPTIONS)
    _require_web_search(response)
    result = response.output_parsed
    if result is None:
        raise LLMResponseError("Azure OpenAI returned no structured result.")
    return result, consulted_source_urls(response)


def _require_web_search(response: Response) -> None:
    if not any(item.type == "web_search_call" and item.status == "completed" for item in response.output):
        raise LLMResponseError("Azure OpenAI did not complete the required web search.")


def _source_identity(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    try:
        url = urlsplit(value.strip())
        if url.scheme not in {"http", "https"} or not url.netloc:
            return ""
        return url._replace(scheme=url.scheme.lower(), netloc=url.netloc.lower(), fragment="").geturl()
    except ValueError:
        return ""


def consulted_source_urls(response: Response) -> list[str]:
    """Return the provider's ordered consulted URLs, deduplicated."""
    urls = {}
    for item in response.output:
        if item.type != "web_search_call" or item.status != "completed":
            continue
        if item.action.type != "search":
            continue
        for source in item.action.sources or []:
            identity = _source_identity(source.url)
            if identity:
                urls.setdefault(identity, source.url)
    return list(urls.values())


def active_url_field(item: dict[str, Any]) -> str:
    return next((field for field in URL_FIELDS if field in item), "url")


def google_search_url(item: dict[str, Any]) -> str:
    for key in _ANCHOR_FIELDS:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return "https://www.google.com/search?q=" + quote_plus(value.strip())
    return ""


def _apply_source_provenance(items: list[dict[str, Any]], sources: list[str]) -> None:
    identities = {_source_identity(url) for url in sources}
    for item in items:
        field = active_url_field(item)
        url = item.get(field)
        identity = _source_identity(url)
        if identity:
            item["_url_source"] = "grounding" if identity in identities else "no_citation"
        else:
            item[field] = google_search_url(item)
            item["_url_source"] = "google_search" if item[field] else "no_anchor"


async def grounded_search_json(prompt: str) -> list[dict[str, Any]]:
    instructions = "Return only a JSON array. Keep citation links out of JSON value text; put plain URLs only in URL fields."
    async with open_llm() as client:
        response = await client.create(
            prompt, instructions=instructions, **_SEARCH_OPTIONS,
        )
    _require_web_search(response)
    text = response_text(response).strip()
    fenced = re.fullmatch(r"\x60\x60\x60(?:json)?\s*([\s\S]*?)\s*\x60\x60\x60", text, flags=re.IGNORECASE)
    if fenced:
        text = fenced.group(1)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        raise LLMResponseError("Azure OpenAI returned invalid grounded-search JSON.") from None
    if not isinstance(parsed, list) or not all(isinstance(item, dict) for item in parsed):
        raise LLMResponseError("Azure OpenAI did not return a JSON array of search results.")
    source_urls = consulted_source_urls(response)
    if parsed and not source_urls:
        raise LLMResponseError("Azure OpenAI returned search claims without consulted sources.")
    _apply_source_provenance(parsed, source_urls)
    return parsed
