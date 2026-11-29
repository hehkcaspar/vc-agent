"""Unit tests for the grounded_extraction module — the bits without
network deps. The full verify+triage+url_fallback orchestrator is
covered by live diagnostic runs against real entities; here we
exercise pure functions and dataclass semantics.

The async tests use ``asyncio.run`` directly rather than
``pytest-asyncio`` because the project's pytest config doesn't
register the async marker — matches the convention in other tests
that drive async code via ``TestClient``.
"""
from __future__ import annotations

import asyncio
import json
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from app.services.grounded_extraction import (
    LedgerStorage,
    apply_url_fallback,
    refine_jsonl,
    triage,
)
from app.services.grounded_extraction.item_verification import VerifyResult
from app.services.grounded_extraction.storage import noop_tombstone


# ── LedgerStorage dataclass semantics ────────────────────────────────


@asynccontextmanager
async def _fake_lock(_subject_id: str):
    yield


def _fake_path(_sid: str, cat: str) -> Path:
    return Path(f"/tmp/{cat}.jsonl")


def test_ledger_storage_default_tombstone_is_noop():
    """noop_tombstone is callable, returns None, and accepts the
    refinement-pipeline call shape."""
    storage = LedgerStorage(jsonl_path=_fake_path, write_lock=_fake_lock)
    assert storage.write_tombstone is noop_tombstone
    # Refinement calls it as `(subject_id, category=..., title=..., reason=...)`.
    result = storage.write_tombstone(
        "subj-1", category="news", title="title", reason="r",
    )
    assert result is None
    assert storage.accept_into is None


def test_ledger_storage_is_frozen():
    """LedgerStorage is hashable + frozen — module-level singletons
    can't be accidentally mutated by callers."""
    storage = LedgerStorage(jsonl_path=_fake_path, write_lock=_fake_lock)
    with pytest.raises(Exception):  # FrozenInstanceError
        storage.accept_into = lambda: None  # type: ignore[misc]


# ── triage decision logic ────────────────────────────────────────────


def test_triage_drops_unconfirmed():
    vr = VerifyResult(
        verdict="unconfirmed", subject_match=False,
        evidence="story is about a different entity sharing the name",
    )
    decision = triage({"title": "x"}, vr, source_category="news")
    assert decision.action == "drop"
    assert "different entity" in decision.reason


def test_triage_keeps_confirmed():
    vr = VerifyResult(verdict="confirmed", subject_match=True)
    decision = triage({"title": "x"}, vr, source_category="news")
    assert decision.action == "keep"


def test_triage_routes_when_category_wrong_with_known_destination():
    vr = VerifyResult(
        verdict="confirmed",
        category_correct=False,
        suggested_category="papers",
        correction_note="this is a paper PDF",
    )
    decision = triage({"title": "x"}, vr, source_category="news")
    assert decision.action == "route"
    assert decision.destination == "papers"


def test_triage_drops_when_category_wrong_no_destination():
    vr = VerifyResult(
        verdict="confirmed",
        category_correct=False,
        suggested_category="something_unknown",
        correction_note="not a news article",
    )
    decision = triage({"title": "x"}, vr, source_category="news")
    assert decision.action == "drop"


def test_triage_keeps_on_verify_error():
    """A flaky verify call shouldn't tombstone the item — keep it
    pending for the next sweep."""
    vr = VerifyResult(verdict="unconfirmed", error="network timeout")
    decision = triage({"title": "x"}, vr, source_category="news")
    assert decision.action == "keep"
    assert "verify_error" in decision.reason


# ── VerifyResult subject-match defence-in-depth ──────────────────────
#
# These are unit tests for the parsing branch in verify_item that
# forces verdict→unconfirmed when subject_match=False. The full
# verify_item function makes a network call so we can't test it here
# without mocking; this exercises the post-parse logic directly.


def test_verify_result_default_subject_match():
    """Legacy callers that don't pass subject_match get True (preserve
    behavior for absent field)."""
    vr = VerifyResult(verdict="confirmed")
    assert vr.subject_match is True


def test_verify_result_subject_match_carries_through():
    vr = VerifyResult(verdict="unconfirmed", subject_match=False)
    assert vr.subject_match is False


# ── verify_item subject-match defence-in-depth ───────────────────────
#
# If the model returns verdict=confirmed but subject_match=False (it
# acknowledges the subject mismatch but forgot to flip the verdict),
# we force the verdict to unconfirmed at parse time. This is what
# stopped Override Co's wrong-subject collisions from leaking through.


@pytest.mark.parametrize("subject_match,expected", [(False, "unconfirmed"), (True, "confirmed")])
def test_verify_item_requires_subject_match(monkeypatch, subject_match, expected):
    from app.services.grounded_extraction import item_verification as verification

    url = "https://example.org/primary"

    async def structured(_prompt, schema):
        return schema(
            verdict="confirmed", subject_match=subject_match, category_correct=True,
            authoritative_url=url, suggested_category="", correction_note="", evidence="test evidence",
        ), [url]

    monkeypatch.setattr(verification, "grounded_structured", structured)
    result = asyncio.run(verification.verify_item(
        {"title": "Synthetic story"}, context="Synthetic entity", source_category="news"
    ))
    assert result.verdict == expected
    assert result.subject_match == subject_match
    assert result.authoritative_url == url


# ── refine_jsonl orchestrator (with a fake LedgerStorage) ────────────


def test_refine_jsonl_no_pending_records_is_noop():
    """When there are no `_refinement_status: pending` records, the
    orchestrator is a fast no-op — it doesn't even touch the network."""
    async def _run():
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "news.jsonl"
            path.write_text(
                json.dumps({"id": "1", "title": "already-finalized",
                            "_refinement_status": "finalized"}) + "\n",
                encoding="utf-8",
            )
            storage = LedgerStorage(
                jsonl_path=lambda _sid, _cat: path,
                write_lock=_fake_lock,
            )
            return await refine_jsonl(
                "subj", "news", context="x", storage=storage,
            )
    result = asyncio.run(_run())
    assert result == {"refined": 0, "kept": 0, "dropped": 0}


def test_refine_jsonl_missing_file_is_noop():
    """When the ledger file doesn't exist, return zero-counts without
    touching anything."""
    async def _run():
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "news.jsonl"  # never written
            storage = LedgerStorage(
                jsonl_path=lambda _sid, _cat: path,
                write_lock=_fake_lock,
            )
            return await refine_jsonl(
                "subj", "news", context="x", storage=storage,
            )
    result = asyncio.run(_run())
    assert result == {"refined": 0, "kept": 0, "dropped": 0}


# ── apply_url_fallback candidate ordering ────────────────────────────


def test_apply_url_fallback_no_anchor_falls_back_to_search():
    """Item with no LLM URL, no chunk URLs, no field URL → falls back
    to a Google search URL on the title (since title is set, the
    search-url helper has something to query)."""
    async def _run():
        item: dict[str, Any] = {"title": "An item"}
        await apply_url_fallback(item)
        return item
    item = asyncio.run(_run())
    assert item.get("_url_source") == "google_search"
    assert item.get("_url_status") == "fallback_search"
    assert (item.get("url") or "").startswith("https://www.google.com/search")


def test_apply_url_fallback_empty_item_has_no_anchor():
    """No title, no URL → no_anchor."""
    async def _run():
        item: dict[str, Any] = {}
        await apply_url_fallback(item)
        return item
    item = asyncio.run(_run())
    assert item.get("_url_source") == "no_anchor"
    assert item.get("_url_status") == "no_anchor"


# ── _new_iso_id same-second escalation (regression for the lex-compare bug) ─


def test_new_iso_id_escalates_to_microsecond_within_same_second():
    """Three calls within the same wall-clock second must produce three
    distinct ids. The original lex-compare was buggy: after the second
    id picked up a microsecond suffix, a third bare-second id would
    lex-sort AFTER it (because 'Z' > '-') and pass the monotonicity
    guard, colliding with the first id. Fixed by comparing per-second
    prefix instead of full lex order."""
    from app.services.portfolio import file_utils as portfolio_fu

    portfolio_fu._last_id_seen.clear()
    ids = [portfolio_fu._new_iso_id("test-eid") for _ in range(5)]
    assert len(ids) == len(set(ids)), (
        f"_new_iso_id produced duplicates: {ids}"
    )

    # Same regression test on the academic side — both file_utils share
    # the bug shape and the fix.
    from app.services.academic import file_utils as academic_fu

    academic_fu._last_id_seen.clear()
    ids2 = [academic_fu._new_iso_id("test-sid") for _ in range(5)]
    assert len(ids2) == len(set(ids2)), (
        f"academic _new_iso_id produced duplicates: {ids2}"
    )


__all__: list[str] = []
