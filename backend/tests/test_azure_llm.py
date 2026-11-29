import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest
from openai import AsyncOpenAI
from pydantic import BaseModel

from app.config import Settings
from app.services import audio_transcription, llm


class Result(BaseModel):
    answer: str


def _response(*output, status="completed", **extra):
    return {
        "id": "resp_test", "created_at": 0, "object": "response",
        "model": "test-deployment", "status": status, "error": None,
        "incomplete_details": None, "instructions": None, "metadata": None,
        "output": output, "parallel_tool_calls": False, "temperature": None,
        "tool_choice": "auto", "tools": [], "top_p": None, **extra,
    }


def _message(content):
    return {"type": "message", "id": "msg_test", "role": "assistant",
            "status": "completed", "content": [content]}


def _text(text):
    return {"type": "output_text", "text": text, "annotations": []}


@asynccontextmanager
async def _llm(handler):
    config = Settings(
        AZURE_OPENAI_FAST_DEPLOYMENT="fast-staging", AZURE_OPENAI_FAST_EFFORT="low"
    )
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    async with AsyncOpenAI(base_url="https://unit.invalid/openai/v1/", api_key="test", http_client=http) as client:
        yield llm.AzureLLM(client, config)


def test_create_sends_chain_and_keeps_ordered_tools():
    def handler(request):
        payload = json.loads(request.content)
        assert request.url.path == "/openai/v1/responses"
        assert payload["model"] == "fast-staging"
        assert payload["reasoning"] == {"effort": "low"}
        assert payload["store"] is True
        assert payload["previous_response_id"] == "resp_previous"
        return httpx.Response(200, json=_response(
            {"type": "reasoning", "id": "rs_test", "summary": []},
            {"type": "function_call", "call_id": "call_test", "name": "read_file",
             "arguments": "{}", "id": "fc_test", "status": "completed"},
        ))

    async def run():
        async with _llm(handler) as client:
            result = await client.create(
                "continue", tier="fast", store=True, previous_response_id="resp_previous"
            )
        assert [part.type for part in result.output] == ["reasoning", "function_call"]

    asyncio.run(run())


def test_parse_uses_strict_schema_and_returns_typed_result():
    def handler(request):
        payload = json.loads(request.content)
        assert payload["text"]["format"]["strict"] is True
        assert payload["store"] is False
        return httpx.Response(200, json=_response(_message(_text('{"answer":"ok"}'))))

    async def run():
        async with _llm(handler) as client:
            result = await client.parse("extract", Result)
        assert result.output_parsed == Result(answer="ok")

    asyncio.run(run())


@pytest.mark.parametrize("status_code, payload", [
    (400, {"error": {"code": "content_filter", "message": "blocked"}}),
    (200, _response(_message(_text('{"answer":')), status="incomplete",
                    incomplete_details={"reason": "content_filter"})),
    (200, _response(_message({"type": "refusal", "refusal": "blocked"}))),
])
def test_filtered_responses_cannot_be_mistaken_for_empty_structured_output(status_code, payload):
    def handler(_request):
        return httpx.Response(status_code, json=payload)

    async def run():
        async with _llm(handler) as client:
            with pytest.raises(llm.LLMContentFilteredError):
                await client.parse("extract", Result)

    asyncio.run(run())


def test_audio_uses_the_deployment_endpoint_and_entra(monkeypatch):
    opened = {}

    @asynccontextmanager
    async def credential():
        yield object()

    async def token():
        return "audio-test-token"

    def token_provider(_credential, scope):
        assert scope == "https://cognitiveservices.azure.com/.default"
        return token

    def handler(request):
        assert request.url.path == "/openai/deployments/speech/audio/transcriptions"
        assert request.url.params["api-version"] == "2025-03-01-preview"
        assert request.headers["authorization"] == "Bearer audio-test-token"
        assert "api-key" not in request.headers
        return httpx.Response(200, json={"text": "Test transcript"})

    azure_client = audio_transcription.AsyncAzureOpenAI

    def client_with_transport(**kwargs):
        opened["client"] = azure_client(
            **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        )
        return opened["client"]

    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "sandbox-test-key")
    monkeypatch.setattr(audio_transcription, "DefaultAzureCredential", credential)
    monkeypatch.setattr(audio_transcription, "get_bearer_token_provider", token_provider)
    monkeypatch.setattr(audio_transcription, "AsyncAzureOpenAI", client_with_transport)

    config = Settings(
        AZURE_OPENAI_AUDIO_ENDPOINT="https://audio.unit.invalid/",
        AZURE_OPENAI_AUDIO_DEPLOYMENT="speech",
    )
    assert asyncio.run(audio_transcription.transcribe_audio("call.wav", b"audio", config)) == "Test transcript"
    assert opened["client"].is_closed()


@pytest.mark.parametrize("endpoint", [
    "https://responses.unit.invalid",
    "https://responses.unit.invalid/openai/v1/",
])
@pytest.mark.parametrize("use_api_key", [True, False])
def test_open_llm_builds_v1_endpoint_and_closes_auth_resources(monkeypatch, endpoint, use_api_key):
    state = {"credential_open": False, "credential_closed": False}

    @asynccontextmanager
    async def credential():
        state["credential_open"] = True
        try:
            yield object()
        finally:
            state["credential_closed"] = True

    async def entra_token():
        return "responses-test-token"

    def token_provider(_credential, scope):
        assert scope == "https://ai.azure.com/.default"
        return entra_token

    def handler(request):
        assert str(request.url) == "https://responses.unit.invalid/openai/v1/responses"
        expected = "responses-test-key" if use_api_key else "responses-test-token"
        assert request.headers["authorization"] == f"Bearer {expected}"
        return httpx.Response(200, json=_response(_message(_text("ok"))))

    openai_client = llm.AsyncOpenAI

    def client_with_transport(**kwargs):
        state["client"] = openai_client(
            **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        )
        return state["client"]

    monkeypatch.setattr(llm, "DefaultAzureCredential", credential)
    monkeypatch.setattr(llm, "get_bearer_token_provider", token_provider)
    monkeypatch.setattr(llm, "AsyncOpenAI", client_with_transport)

    config = Settings(
        AZURE_OPENAI_ENDPOINT=endpoint,
        AZURE_OPENAI_API_KEY="responses-test-key" if use_api_key else "",
    )

    async def run():
        async with llm.open_llm(config) as client:
            assert (await client.create("test")).output_text == "ok"

    asyncio.run(run())
    assert state["client"].is_closed()
    assert state["credential_open"] == (not use_api_key)
    assert state["credential_closed"] == (not use_api_key)
