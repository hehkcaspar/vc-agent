"""Azure OpenAI Responses clients for portfolio and academic workflows."""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Literal, TypeVar, TypedDict, Unpack

from azure.identity.aio import DefaultAzureCredential, get_bearer_token_provider
from openai import AsyncOpenAI, BadRequestError
from openai.types.responses import (
    ParsedResponse,
    Response,
    ResponseIncludable,
    ResponseInputParam,
    ResponseTextConfigParam,
    ToolParam,
)
from openai.types.responses.response_create_params import ToolChoice
from openai.types.shared_params import Reasoning
from pydantic import BaseModel

from app.config import Settings, settings

ModelTier = Literal["reasoning", "fast"]
T = TypeVar("T", bound=BaseModel)


class LLMResponseError(RuntimeError):
    """The API did not produce a usable response."""


class LLMContentFilteredError(LLMResponseError):
    """The provider blocked or refused the request or its response."""


class ResponseOptions(TypedDict, total=False):
    instructions: str
    text: ResponseTextConfigParam
    previous_response_id: str
    tools: list[ToolParam]
    tool_choice: ToolChoice
    include: list[ResponseIncludable]
    max_output_tokens: int


_FILTER_MESSAGE = "Azure OpenAI blocked the request or response under its content policy."


def _reject_failed_response(status: str | None, reason: str | None, error_code: str | None) -> None:
    if reason == "content_filter" or error_code == "content_filter":
        raise LLMContentFilteredError(_FILTER_MESSAGE)
    if status in {"incomplete", "failed", "cancelled"}:
        raise LLMResponseError(f"Azure OpenAI response ended with status {status}.")


def _check_response(response: Response) -> None:
    _reject_failed_response(
        response.status,
        response.incomplete_details.reason if response.incomplete_details else None,
        response.error.code if response.error else None,
    )
    for item in response.output:
        if item.type == "message" and any(part.type == "refusal" for part in item.content):
            raise LLMContentFilteredError(_FILTER_MESSAGE)


class AzureLLM:
    def __init__(self, client: AsyncOpenAI, config: Settings):
        self._client = client
        self._config = config

    def _deployment(self, tier: ModelTier) -> tuple[str, Reasoning]:
        if tier == "fast":
            return self._config.AZURE_OPENAI_FAST_DEPLOYMENT, {
                "effort": self._config.AZURE_OPENAI_FAST_EFFORT
            }
        return self._config.AZURE_OPENAI_REASONING_DEPLOYMENT, {
            "effort": self._config.AZURE_OPENAI_REASONING_EFFORT
        }

    async def create(
        self,
        input: str | ResponseInputParam,
        *,
        tier: ModelTier = "reasoning",
        store: bool = False,
        **options: Unpack[ResponseOptions],
    ) -> Response:
        """Return all ordered output items, including reasoning and tool calls."""
        deployment, reasoning = self._deployment(tier)
        try:
            response = await self._client.responses.create(
                model=deployment, reasoning=reasoning, input=input, store=store, **options
            )
        except BadRequestError as exc:
            if exc.code == "content_filter":
                raise LLMContentFilteredError(_FILTER_MESSAGE) from None
            raise
        _check_response(response)
        return response

    async def parse(
        self,
        input: str | ResponseInputParam,
        schema: type[T],
        *,
        tier: ModelTier = "reasoning",
        store: bool = False,
        **options: Unpack[ResponseOptions],
    ) -> ParsedResponse[T]:
        """Parse a strict Pydantic result while retaining the response sources."""
        deployment, reasoning = self._deployment(tier)
        try:
            raw = await self._client.responses.with_raw_response.parse(
                model=deployment, reasoning=reasoning, input=input, store=store,
                text_format=schema, **options,
            )
        except BadRequestError as exc:
            if exc.code == "content_filter":
                raise LLMContentFilteredError(_FILTER_MESSAGE) from None
            raise
        # The schema parser sees partial JSON before it sees a filtered status.
        payload = raw.http_response.json()
        _reject_failed_response(
            payload.get("status"),
            (payload.get("incomplete_details") or {}).get("reason"),
            (payload.get("error") or {}).get("code"),
        )
        response = raw.parse()
        _check_response(response)
        if response.output_parsed is None:
            raise LLMResponseError("Azure OpenAI returned no structured result.")
        return response


def responses_base_url(config: Settings) -> str:
    endpoint = config.AZURE_OPENAI_ENDPOINT.strip().rstrip("/")
    if not endpoint:
        raise ValueError("AZURE_OPENAI_ENDPOINT is required")
    return endpoint.removesuffix("/openai/v1") + "/openai/v1/"


@asynccontextmanager
async def open_llm(config: Settings = settings) -> AsyncIterator[AzureLLM]:
    """Open a reusable client for the lifetime of an application or job."""
    base_url = responses_base_url(config)
    async with AsyncExitStack() as resources:
        api_key = config.AZURE_OPENAI_API_KEY.strip()
        if api_key:
            client = AsyncOpenAI(base_url=base_url, api_key=api_key)
        else:
            credential = await resources.enter_async_context(DefaultAzureCredential())
            client = AsyncOpenAI(
                base_url=base_url,
                api_key=get_bearer_token_provider(credential, "https://ai.azure.com/.default"),
            )
        yield AzureLLM(await resources.enter_async_context(client), config)
