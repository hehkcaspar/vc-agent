"""Verify a single grounded item against sources consulted by Azure web search."""
from __future__ import annotations

import logging
from typing import Any, Literal

from pydantic import BaseModel

from app.services.llm import LLMContentFilteredError
from app.services.research_llm import grounded_structured

logger = logging.getLogger(__name__)

class _Judgment(BaseModel):
    verdict: Literal["confirmed", "partial", "unconfirmed"]
    authoritative_url: str
    category_correct: bool
    subject_match: bool
    suggested_category: str
    correction_note: str
    evidence: str


class VerifyResult(BaseModel):
    verdict: str = "unconfirmed"          # confirmed | partial | unconfirmed
    authoritative_url: str = ""           # quoted consulted URL
    category_correct: bool = True
    # Did the search result describe the SAME ENTITY as in SUBJECT
    # CONTEXT (vs. a different entity sharing the name)? Defaults True
    # so legacy parsers that don't supply this field don't accidentally
    # block confirmed results — but we OVERRIDE verdict to "unconfirmed"
    # downstream when subject_match is False, regardless of what the
    # model wrote in `verdict` (defence in depth).
    subject_match: bool = True
    # When category_correct is False, what category does it actually
    # belong to? One of: news | patents | startups | red_flags | papers
    # (or empty if the verifier couldn't tell). Triage uses this to
    # decide whether to DROP or ROUTE.
    suggested_category: str = ""
    correction_note: str = ""
    evidence: str = ""
    # Ordered URLs returned by the provider as consulted sources.
    grounding_urls: list[str] = []
    # True when the call itself failed (network, parse, etc.). Callers
    # should treat this as "unconfirmed" but not tombstone — it's flaky,
    # not a hallucination.
    error: str = ""


_PROMPT = (
    "You MUST use web search to verify ONE specific item. Do NOT rely "
    "on training-data memory alone — ground every claim in the search "
    "results you retrieve.\n\n"
    "SUBJECT CONTEXT: {context}\n\n"
    "ITEM UNDER REVIEW\n"
    "  source category: {category}\n"
    "  title / name: {title}\n"
    "  summary / claim: {summary}\n\n"
    "Your job, in this exact order:\n\n"
    "1. **EXISTENCE**: Search for this item. Does a story / paper / "
    "patent / company-event matching the title and summary actually "
    "exist on the open web? If your search surfaces nothing matching, "
    "the verdict is `unconfirmed` — STOP here and explain in `evidence`.\n\n"
    "2. **SUBJECT IDENTITY** (MOST IMPORTANT — read carefully): "
    "Many companies, products, and people share names. The item must "
    "be about THE SAME ENTITY described in SUBJECT CONTEXT, not a "
    "different entity that happens to share part of the name. "
    "Cross-check at least one corroborating signal from SUBJECT "
    "CONTEXT against the search result:\n"
    "   - For companies: founders' names, sector, HQ, recent funding, "
    "founding year, distinctive product line.\n"
    "   - For people: institution / employer, research areas, "
    "co-authors, degrees, location.\n"
    "If the search result is about a DIFFERENT entity sharing the "
    "name (e.g. SUBJECT CONTEXT names a fintech founder 'John Smith' "
    "but the search hits an actor 'John Smith'; or SUBJECT CONTEXT "
    "describes a chronic-pain startup 'Override Health' but the "
    "ITEM is about a code-management product also called 'Override') "
    "→ verdict is `unconfirmed` with evidence "
    "'subject mismatch: <what entity it's actually about>'. Do NOT "
    "return `confirmed` for stories about a same-named DIFFERENT "
    "entity, even when those stories are real.\n\n"
    "3. **CATEGORY**: Is the source category correct? Classify the "
    "ITEM itself by its MEDIUM, not by what the item is about. Use "
    "the 'click test': if the authoritative URL opens a(n) ...\n"
    "   - news article, press release, blog post, podcast page, "
    "university announcement → news\n"
    "   - research-paper record (arXiv abstract, journal article page, "
    "NeurIPS/ICML/ICLR/CVPR proceedings, PDF of the paper itself) → "
    "papers\n"
    "   - patent-office record (patents.google.com, uspto.gov, "
    "lens.org, epo.org, wipo.int) with a real patent number → patents\n"
    "   - commercial company homepage or company press release → "
    "startups\n"
    "   - documented reputational concern (retraction notice, ORI "
    "finding, lawsuit filing, etc.) → red_flags\n\n"
    "Critical category distinctions (do NOT confuse these):\n"
    "   - A news article ABOUT a paper is **news**, not papers. The "
    "medium is the article page, not the paper. Only classify as "
    "papers when the URL would land on the paper's own publication "
    "record / abstract / PDF.\n"
    "   - Writeups of research on a university or lab site (MIT News, "
    "research.umich.edu, mit-ibm.watson.ai, etc.) are **news**.\n"
    "   - A research paper that also inspired a patent filing stays "
    "**papers** unless the URL you surface is an actual patent-office "
    "record with a patent number.\n\n"
    "4. If the source category is WRONG, pick the category the item "
    "actually belongs to from the list above (news | patents | startups "
    "| red_flags | papers). Leave empty only if nothing in that list "
    "fits.\n\n"
    "5. **AUTHORITATIVE URL**: Identify the single authoritative URL "
    "(the primary / official source). Prefer the actual event page, "
    "patent-office record, company homepage, or news article — NOT "
    "aggregator pages or generic hubs.\n\n"
    "Verdict logic:\n"
    "  `confirmed`    — both EXISTENCE and SUBJECT IDENTITY pass.\n"
    "  `unconfirmed`  — EXISTENCE failed OR SUBJECT IDENTITY failed "
    "(use evidence to say which).\n"
    "  `partial`      — story exists about our subject but key facts "
    "in title/summary are off (e.g. wrong amount, wrong year).\n\n"
    "Return a JSON object only:\n"
    '{{"verdict": "confirmed" | "partial" | "unconfirmed",\n'
    '  "subject_match": true | false,\n'
    '  "category_correct": true | false,\n'
    '  "suggested_category": "<news|patents|startups|red_flags|papers>" '
    '(only when category_correct is false; else empty),\n'
    '  "correction_note": "<if category wrong or facts off, explain; '
    'else empty>",\n'
    '  "authoritative_url": "<best URL from your search, or empty>",\n'
    '  "evidence": "<one sentence: what you found AND whether it was '
    'about our SUBJECT or a different entity sharing the name>"}}\n'
)


async def verify_item(
    item: dict[str, Any],
    *,
    context: str,
    source_category: str,
) -> VerifyResult:
    """Run one grounded-search verification for one item."""
    title = item.get("title") or item.get("name") or item.get("claim") or ""
    summary = (
        item.get("summary")
        or item.get("one_liner")
        or item.get("source_summary")
        or item.get("abstract")
        or ""
    )
    if not title:
        return VerifyResult(verdict="unconfirmed",
                            error="no title/name/claim on item")

    prompt = _PROMPT.format(
        context=context or "n/a",
        category=source_category,
        title=str(title)[:300],
        summary=str(summary)[:400],
    )

    try:
        judgment, sources = await grounded_structured(prompt, _Judgment)
    except LLMContentFilteredError:
        raise
    except Exception as exc:
        logger.warning("Web verification failed (%s)", type(exc).__name__)
        return VerifyResult(error="Azure OpenAI web verification failed.")

    verdict = judgment.verdict if judgment.subject_match else "unconfirmed"
    url = judgment.authoritative_url.strip()
    if url not in sources:
        url = ""
    return VerifyResult(
        verdict=verdict,
        authoritative_url=url,
        subject_match=judgment.subject_match,
        category_correct=judgment.category_correct,
        suggested_category=judgment.suggested_category.strip().lower(),
        correction_note=judgment.correction_note.strip(),
        evidence=judgment.evidence.strip(),
        grounding_urls=sources,
        error="The verdict lacks a consulted authoritative URL." if verdict != "unconfirmed" and not url else "",
    )


__all__ = ["verify_item", "VerifyResult"]
