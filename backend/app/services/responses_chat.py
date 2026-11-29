"""Shared Azure OpenAI calls for chat, presets and attached-file analysis."""

from collections.abc import Sequence

from openai import BadRequestError, NotFoundError
from openai.types.responses import Response, ResponseInputContentParam, ResponseInputParam

from app.services.llm import LLMResponseError, ModelTier, ResponseOptions, open_llm


def response_chain_expired(exc: Exception) -> bool:
    if isinstance(exc, (BadRequestError, NotFoundError)):
        return exc.code == "previous_response_not_found" or exc.param == "previous_response_id"
    return False


def response_text(response: Response) -> str:
    text = response.output_text
    if not text.strip():
        raise LLMResponseError("Azure OpenAI returned no text.")
    return text


async def run_chat_response(
    *,
    instructions: str,
    message: str,
    history: Sequence[tuple[str, str]] = (),
    attachments: Sequence[ResponseInputContentParam] = (),
    previous_response_id: str | None = None,
    web_search: bool = False,
    json_object: bool = False,
    store: bool = False,
    tier: ModelTier = "reasoning",
) -> Response:
    turns: ResponseInputParam = []
    if not previous_response_id:
        for role, content in history:
            if content.strip():
                turns.append({"role": "assistant" if role == "assistant" else "user", "content": content})
    turns.append({"role": "user", "content": [{"type": "input_text", "text": message}, *attachments]})

    options: ResponseOptions = {"instructions": instructions}
    if previous_response_id:
        options["previous_response_id"] = previous_response_id
    if web_search:
        options["tools"] = [{"type": "web_search"}]
    if json_object:
        options["text"] = {"format": {"type": "json_object"}}

    async with open_llm() as client:
        return await client.create(turns, tier=tier, store=store, **options)
