"""Azure Responses ReAct agent with workspace-scoped tools."""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Callable, List, Optional, Sequence, Tuple

from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from openai import BadRequestError

from langchain.agents import create_agent as create_langchain_agent
from langchain.agents.middleware import AgentMiddleware, SummarizationMiddleware
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.types import Overwrite

from app.config import settings
from app.services.llm import LLMContentFilteredError, responses_base_url
from app.services.prompt_assembly import EntityBrief, build_agent_system_prompt
from app.services.storage import storage
from app.services.legal_template_tools import build_legal_template_tools
from app.services.workspace import WorkspaceService
from app.services.workspace_tools import build_workspace_tools


def _notify_status(on_status: Optional[Callable[[str], None]], msg: str) -> None:
    if not on_status:
        return
    try:
        on_status(msg)
    except Exception:
        pass


def history_to_lc_messages(
    history: Sequence[Tuple[str, str]], user_text: str
) -> List[BaseMessage]:
    msgs: List[BaseMessage] = []
    for role, text in history:
        if role == "user":
            msgs.append(HumanMessage(content=text))
        else:
            msgs.append(AIMessage(content=text))
    msgs.append(HumanMessage(content=user_text))
    return msgs


def _extract_last_text(messages: Sequence[BaseMessage]) -> str:
    """Extract text content from the last message in the list.

    Handles both plain string content and list-of-blocks content (Responses
    returns ``[{"type": "text", "text": "...", "extras": {...}}]``).
    """
    last = messages[-1] if messages else None
    if last is None:
        return ""
    c = getattr(last, "content", None)
    if isinstance(c, str):
        if c.strip():
            return c
    elif isinstance(c, list):
        parts = []
        for block in c:
            if isinstance(block, dict) and block.get("type") == "refusal":
                raise LLMContentFilteredError("Azure OpenAI refused to complete the agent request.")
            if isinstance(block, dict) and block.get("type") in ("text", "output_text"):
                parts.append(block.get("text") or "")
            elif isinstance(block, str):
                parts.append(block)
        text = "\n".join(parts)
        if text.strip():
            return text

    return ""


@lru_cache(maxsize=1)
def _entra_provider():
    return get_bearer_token_provider(DefaultAzureCredential(), "https://ai.azure.com/.default")


def build_agent_chat_model() -> ChatOpenAI:
    return ChatOpenAI(
        base_url=responses_base_url(settings),
        api_key=settings.AZURE_OPENAI_API_KEY.strip() or _entra_provider(),
        model=settings.AZURE_OPENAI_REASONING_DEPLOYMENT,
        reasoning={"effort": settings.AZURE_OPENAI_REASONING_EFFORT},
        use_responses_api=True,
        output_version="responses/v1",
        store=False,
    )


class RepairInterruptedToolCalls(AgentMiddleware):
    """Close pending tool calls in a restored message history."""

    def before_agent(self, state, runtime):
        messages = state["messages"]
        resolved = {item.tool_call_id for item in messages if isinstance(item, ToolMessage)}
        patched = []
        for message in messages:
            patched.append(message)
            if isinstance(message, AIMessage):
                for call in message.tool_calls:
                    if call.get("id") and call["id"] not in resolved:
                        patched.append(ToolMessage(
                            name=call["name"], tool_call_id=call["id"],
                            content="This earlier tool call was interrupted before returning.",
                        ))
        if len(patched) != len(messages):
            return {"messages": Overwrite(patched)}
        return None


def create_react_portfolio_agent(
    *,
    entity: EntityBrief,
    system_prompt_extras: str,
    session_id: str,
    run_id: Optional[str] = None,
    on_status: Optional[Callable[[str], None]] = None,
    preset_id: Optional[str] = None,
    include_web_search: bool = False,
    tool_allowlist: Optional[Sequence[str]] = None,
):
    model = build_agent_chat_model()
    tools = build_workspace_tools(
        entity.entity_id, session_id, run_id, WorkspaceService(storage),
        on_status=on_status, preset_id=preset_id,
    ) + build_legal_template_tools(on_status=on_status)

    if tool_allowlist is not None:
        tools = [tool for tool in tools if tool.name in tool_allowlist]
    if include_web_search and (tool_allowlist is None or "web_search" in tool_allowlist):
        tools.append({"type": "web_search"})

    return create_langchain_agent(
        model=model,
        tools=tools,
        system_prompt=build_agent_system_prompt(entity, extras=system_prompt_extras),
        middleware=[
            RepairInterruptedToolCalls(),
            SummarizationMiddleware(model=model, trigger=("tokens", 96_000), keep=("messages", 24)),
        ],
    )


def invoke_react_portfolio_agent(
    agent,
    lc_messages: List[BaseMessage],
    on_status: Optional[Callable[[str], None]] = None,
    recursion_limit: Optional[int] = None,
) -> Tuple[str, Any]:
    """Invoke a ReAct agent.

    ``recursion_limit`` overrides the env-configured default for presets
    that need more headroom (Initial Screening's multi-section research
    needs ~60-80 tool calls in a rich workspace).
    """
    _notify_status(on_status, "Model running (may take a while)...")
    limit = (
        recursion_limit
        if recursion_limit and recursion_limit > 0
        else settings.CHAT_AGENT_RECURSION_LIMIT
    )
    cfg = {"recursion_limit": limit}
    try:
        result = agent.invoke({"messages": lc_messages}, config=cfg)
    except BadRequestError as exc:
        if exc.code == "content_filter":
            raise LLMContentFilteredError("Azure OpenAI blocked the agent request or response.") from None
        raise
    _notify_status(on_status, "Composing reply...")
    messages_out = result.get("messages") or []
    text = _extract_last_text(messages_out)
    return text, result
