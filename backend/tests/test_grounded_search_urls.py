"""Grounded search must distinguish consulted URLs from model assertions."""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from app.services import research_llm
from app.services.llm import LLMContentFilteredError, LLMResponseError


def _search_response(items, urls=(), *, completed=True):
    return SimpleNamespace(
        output_text=json.dumps(items, ensure_ascii=False),
        output=[SimpleNamespace(
            type="web_search_call", status="completed" if completed else "failed",
            action=SimpleNamespace(
                type="search", sources=[SimpleNamespace(url=url) for url in urls]
            ),
        )],
    )


def _install_response(monkeypatch, response):
    class Client:
        async def create(self, _prompt, **options):
            assert options["tool_choice"] == {"type": "web_search"}
            assert options["include"] == ["web_search_call.action.sources"]
            if isinstance(response, Exception):
                raise response
            return response

    @asynccontextmanager
    async def open_client():
        yield Client()

    monkeypatch.setattr(research_llm, "open_llm", open_client)


def test_search_only_attributes_consulted_urls(monkeypatch):
    consulted = "https://example.org/report"
    items = [
        {"title": "赛源 – report", "source_url": consulted + "#section"},
        {"title": "Claim with a different URL", "url": "https://example.org/elsewhere"},
        {"title": "A result to review", "url": ""},
    ]
    _install_response(monkeypatch, _search_response(items, [consulted]))
    results = asyncio.run(research_llm.grounded_search_json("synthetic search"))
    assert results[0]["_url_source"] == "grounding"
    assert results[0]["source_url"] == consulted + "#section"
    assert results[1]["_url_source"] == "no_citation"
    assert results[2]["url"] == "https://www.google.com/search?q=A+result+to+review"


def test_search_can_return_a_real_empty_result(monkeypatch):
    _install_response(monkeypatch, _search_response([]))
    assert asyncio.run(research_llm.grounded_search_json("synthetic search")) == []


@pytest.mark.parametrize("response,error", [
    (_search_response([], completed=False), LLMResponseError),
    (_search_response([{"title": "Unbacked claim"}]), LLMResponseError),
    (LLMContentFilteredError("Filtered"), LLMContentFilteredError),
])
def test_search_failure_or_filter_is_explicit(monkeypatch, response, error):
    _install_response(monkeypatch, response)
    with pytest.raises(error):
        asyncio.run(research_llm.grounded_search_json("synthetic search"))
