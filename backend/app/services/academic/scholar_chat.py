"""Scholar chat through Azure Responses with scholar-scoped tools."""
from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from typing import Any, cast

from openai import OpenAIError
from openai.types.responses import ResponseFunctionToolCall, ResponseInputParam, ToolParam

from app.config import settings
from app.services.llm import LLMResponseError, open_llm
from app.services.responses_chat import response_chain_expired, response_text

from .fact_store import current_state
from .file_utils import latest_record, read_records
from .refresh_dispatcher import trigger_refresh

logger = logging.getLogger(__name__)

# Safety cap on the agentic loop — prevents runaway tool use.
_MAX_TOOL_ITERATIONS = 6


_CHAT_SYSTEM_PROMPT_TEMPLATE = """\
You are the research analyst assigned to scholar `{scholar_id}` in a
VC portfolio. Answer analyst questions grounded in this scholar's
dossier. Be evidence-based, concise, and flag anything unknown
honestly.

You have tools:
- `read_fact_store` — read the scholar's current profile, attributed
  metrics, peer group, active red flags, latest per-dim evaluations,
  and the latest narrative. Call this first if the analyst asks about
  current state.
- `read_dim_history(dim_id)` — full JSONL history for one dimension
  (use when the analyst asks how a score changed over time).
- `trigger_refresh(source_id, reason)` — kick a Layer 2 refresher
  (`semantic_scholar_papers`, `google_scholar_stats`, `patents_web`,
  `news_web`, `startups_web`, `red_flags_watch`). Only call
  this when the analyst explicitly asks for fresher data or you have
  a clear reason to believe the fact store is stale for the question.
- `log_event(event_type, title, summary, significance)` — append a
  note to events.jsonl. Use this for user corrections
  ("flag is actually dismissed", "phase is wrong", new info analyst
  shares). Keep titles short.
- `web_search` (built-in) — for facts not in the fact store.

Rules:
- Ground every factual claim in fact-store data or grounded search.
- Do NOT fabricate scores, citations, or URLs.
- Keep answers short by default; expand only when asked.
- When correcting the dossier, use `log_event`; never claim a change
  happened silently.
"""


_FUNCTION_DECLARATIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "strict": False,
        "name": "read_fact_store",
        "description": (
            "Return the current snapshot of this scholar: profile, "
            "attributed metrics, peer group, active red flags, "
            "latest per-dim evaluations, and latest narrative."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "type": "function",
        "strict": False,
        "name": "read_dim_history",
        "description": (
            "Return the full JSONL history for one dimension "
            "(every triage + scored run), most recent first."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "dim_id": {
                    "type": "string",
                    "description": (
                        "One of: academic_excellence, "
                        "tech_transfer_experience, founder_potential, "
                        "growth_trajectory"
                    ),
                },
                "limit": {
                    "type": "integer",
                    "description": "Max records to return. Default 10.",
                },
            },
            "required": ["dim_id"],
        },
    },
    {
        "type": "function",
        "strict": False,
        "name": "trigger_refresh",
        "description": (
            "Request a fresh run of a Layer 2 source fetcher. "
            "Use only when the analyst asks for fresh data or there "
            "is clear reason to believe the fact store is stale."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "source_id": {
                    "type": "string",
                    "description": (
                        "One of: semantic_scholar_papers, "
                        "google_scholar_stats, patents_web, news_web, "
                        "startups_web, red_flags_watch"
                    ),
                },
                "reason": {
                    "type": "string",
                    "description": "One-sentence reason for the refresh.",
                },
            },
            "required": ["source_id", "reason"],
        },
    },
    {
        "type": "function",
        "strict": False,
        "name": "log_event",
        "description": (
            "Append a note to the scholar's events.jsonl. Use for "
            "analyst corrections, new facts the analyst shares, or "
            "notable observations from this chat."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "event_type": {
                    "type": "string",
                    "description": (
                        "Short type tag: 'user_note', 'correction', "
                        "'observation', etc."
                    ),
                },
                "title": {"type": "string", "description": "Short title."},
                "summary": {"type": "string", "description": "1-3 sentence detail."},
                "significance": {
                    "type": "string",
                    "description": "low | medium | high",
                },
            },
            "required": ["event_type", "title"],
        },
    },
    {"type": "web_search"},
]


# ── Tool implementations ──────────────────────────────────────────────


def _initial_snapshot(scholar_id: str) -> dict[str, Any]:
    snap = current_state(scholar_id)
    dim_snapshots: dict[str, Any] = {}
    for dim_id in (
        "academic_excellence",
        "tech_transfer_experience",
        "founder_potential",
        "growth_trajectory",
    ):
        for rec in reversed(read_records(scholar_id, f"evaluations/{dim_id}")):
            if "score" in rec:
                dim_snapshots[dim_id] = rec
                break
    return {
        "scholar_id": scholar_id,
        "profile": {
            "name": (snap.profile or {}).get("name"),
            "affiliation": (snap.profile or {}).get("affiliation"),
            "metrics": (snap.profile or {}).get("metrics"),
            "research_areas": (snap.profile or {}).get("research_areas"),
            "identity": (snap.profile or {}).get("identity"),
        },
        "peer_group": snap.peer_group,
        "attributed_metrics": snap.attributed_metrics,
        "paper_count": len(snap.papers),
        "top_papers": sorted(
            snap.papers,
            key=lambda p: int(p.get("citations") or 0),
            reverse=True,
        )[:10],
        "active_red_flags": snap.red_flags_active,
        "latest_evals": dim_snapshots,
        "latest_narrative": latest_record(scholar_id, "narrative"),
    }


async def _tool_read_fact_store(scholar_id: str, args: dict) -> dict[str, Any]:
    return _initial_snapshot(scholar_id)


async def _tool_read_dim_history(scholar_id: str, args: dict) -> dict[str, Any]:
    dim_id = args.get("dim_id") or ""
    limit = int(args.get("limit") or 10)
    recs = read_records(scholar_id, f"evaluations/{dim_id}")
    return {"dim_id": dim_id, "items": list(reversed(recs))[:limit]}


async def _tool_trigger_refresh(scholar_id: str, args: dict) -> dict[str, Any]:
    source_id = args.get("source_id") or ""
    reason = args.get("reason") or "chat_requested"
    try:
        result = await trigger_refresh(
            scholar_id, source_id, mode="incremental", reason=reason
        )
        return {"ok": True, "result": result}
    except Exception as e:
        return {"ok": False, "error": str(e)}


async def _tool_log_event(scholar_id: str, args: dict) -> dict[str, Any]:
    from .events_sync import log_event

    event_id = await log_event(
        scholar_id,
        event_type=args.get("event_type") or "user_note",
        title=args.get("title") or "",
        significance=args.get("significance") or "low",
        payload={"summary": args.get("summary") or ""},
    )
    return {"ok": True, "id": event_id}


_TOOL_DISPATCH = {
    "read_fact_store": _tool_read_fact_store,
    "read_dim_history": _tool_read_dim_history,
    "trigger_refresh": _tool_trigger_refresh,
    "log_event": _tool_log_event,
}


async def _execute_function_call(scholar_id: str, call: ResponseFunctionToolCall) -> Any:
    fn = _TOOL_DISPATCH.get(call.name)
    if fn is None:
        return {"ok": False, "error": f"unknown tool '{call.name}'"}
    try:
        args = json.loads(call.arguments)
    except json.JSONDecodeError:
        return {"ok": False, "error": "arguments must be a JSON object"}
    if not isinstance(args, dict):
        return {"ok": False, "error": "arguments must be a JSON object"}
    try:
        return await fn(scholar_id, args)
    except Exception:
        logger.exception("scholar_chat: tool %s failed", call.name)
        return {"ok": False, "error": "Scholar tool failed."}


async def send_chat_turn(
    scholar_id: str,
    user_message: str,
    *,
    previous_response_id: str | None = None,
    history: Sequence[tuple[str, str]] = (),
) -> tuple[str, str | None]:
    """Run one turn, including tool results in their request order."""
    instructions = _CHAT_SYSTEM_PROMPT_TEMPLATE.format(scholar_id=scholar_id)
    store = settings.AZURE_OPENAI_RESPONSE_TTL_DAYS > 0
    turn = cast(ResponseInputParam, [{"role": "user", "content": user_message}])
    fresh_input: ResponseInputParam = [
        {"role": "assistant" if role == "assistant" else "user", "content": content}
        for role, content in history
    ]
    fresh_input.extend(turn)
    inputs = turn if previous_response_id else fresh_input
    options = {"instructions": instructions, "tools": _FUNCTION_DECLARATIONS}
    async with open_llm() as client:
        try:
            response = await client.create(
                inputs, previous_response_id=previous_response_id,
                store=store, include=["reasoning.encrypted_content"], **options,
            )
        except OpenAIError as exc:
            if not previous_response_id or not response_chain_expired(exc):
                raise
            previous_response_id = None
            inputs = fresh_input
            response = await client.create(
                inputs, store=store, include=["reasoning.encrypted_content"], **options,
            )

        for _ in range(_MAX_TOOL_ITERATIONS):
            calls = [item for item in response.output if item.type == "function_call"]
            if not calls:
                return response_text(response), response.id if store else None

            results: ResponseInputParam = []
            for call in calls:
                result = await _execute_function_call(scholar_id, call)
                results.append({
                    "type": "function_call_output", "call_id": call.call_id,
                    "output": json.dumps(result, ensure_ascii=False, default=str),
                })

            if store:
                # The stored response preserves the full ordered output,
                # including reasoning, when the tool results are submitted.
                previous_response_id = response.id
                inputs = results
            else:
                replay = [item.model_dump(exclude_none=True) for item in response.output]
                inputs.extend(cast(ResponseInputParam, replay))
                inputs.extend(results)
            response = await client.create(
                inputs, previous_response_id=previous_response_id,
                store=store, include=["reasoning.encrypted_content"], **options,
            )

        if not any(item.type == "function_call" for item in response.output):
            return response_text(response), response.id if store else None
        raise LLMResponseError("Scholar chat exceeded the tool-call iteration limit.")
