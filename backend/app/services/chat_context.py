"""Build Azure Responses content and workspace pointers from selected nodes."""

from __future__ import annotations

import asyncio
import base64
import json
import mimetypes
from typing import List, Tuple

from openai.types.responses import ResponseInputContentParam

from app.config import settings
from app.models import WorkspaceNode
from app.services.audio_transcription import transcribe_audio
from app.services.document_text import compress_pdf, extract_pdf_text
from app.services.office_extractors import extract_office_text
from app.services.storage import storage

MAX_ATTACHMENTS = 10
MAX_TEXT_CHARS = 200_000


def _truncate_text(text: str, max_chars: int = MAX_TEXT_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 20] + "\n\n…(truncated)"


def _node_label(node: WorkspaceNode) -> str:
    meta = {}
    if node.metadata_json:
        try:
            meta = json.loads(node.metadata_json)
        except Exception:
            pass
    dtype = meta.get("deliverable_type", "")
    label = f"id={node.id} file={node.name}"
    if dtype:
        label += f" type={dtype}"
    if node.version and node.version > 1:
        label += f" v{node.version}"
    return label


async def build_context_parts(
    nodes: List[WorkspaceNode],
) -> Tuple[List[ResponseInputContentParam], List[str]]:
    """Return supported attachments and warnings for anything omitted."""
    parts: List[ResponseInputContentParam] = []
    warnings: List[str] = []
    cap = settings.CHAT_MAX_ATTACHMENT_BYTES
    for node in nodes:
        if node.node_type == "folder":
            continue
        if len(parts) >= MAX_ATTACHMENTS:
            warnings.append("Attachment limit reached; some files omitted.")
            break
        label = _node_label(node)
        if node.node_type == "bookmark":
            parts.append({"type": "input_text", "text": f"--- Bookmark {label} ---\n{node.url or ''}"})
            continue
        mime = (node.mime_type or "").strip().lower() or mimetypes.guess_type(node.name)[0] or "application/octet-stream"
        if mime.startswith("video/"):
            warnings.append(f"{node.name}: video attachments are unsupported.")
            continue
        # PDFs may fit after Ghostscript compression. Other oversized files can be skipped before reading.
        if mime != "application/pdf" and node.size_bytes and node.size_bytes > cap:
            warnings.append(f"{node.name} exceeds the {cap}-byte attachment limit.")
            continue
        if not node.storage_key:
            warnings.append(f"{node.name}: no stored file.")
            continue
        try:
            raw = await storage.read_file(node.storage_key)
        except (OSError, ValueError):
            warnings.append(f"{node.name}: could not read the stored file.")
            continue

        if mime == "application/pdf":
            pdf = await asyncio.to_thread(compress_pdf, raw, target_bytes=cap)
            if pdf is None and len(raw) <= cap:
                pdf = raw
            if pdf is not None:
                b64 = base64.b64encode(pdf).decode("ascii")
                parts.append({
                    "type": "input_file", "filename": node.name,
                    "file_data": f"data:application/pdf;base64,{b64}",
                })
                continue
            text = await asyncio.to_thread(extract_pdf_text, raw, max_chars=MAX_TEXT_CHARS)
        elif len(raw) > cap:
            warnings.append(f"{node.name} exceeds the {cap}-byte attachment limit.")
            continue
        elif mime in {"image/png", "image/jpeg", "image/jpg", "image/webp", "image/gif"}:
            image_type = "image/jpeg" if mime == "image/jpg" else mime
            b64 = base64.b64encode(raw).decode("ascii")
            parts.append({"type": "input_image", "detail": "auto", "image_url": f"data:{image_type};base64,{b64}"})
            continue
        elif mime.startswith("audio/"):
            try:
                text = await transcribe_audio(node.name, raw)
            except Exception:
                warnings.append(f"{node.name}: audio transcription failed.")
                continue
            label = f"{label} (audio transcript)"
        elif mime.startswith("image/"):
            warnings.append(f"{node.name}: unsupported image type {mime}.")
            continue
        else:
            text = await asyncio.to_thread(extract_office_text, raw, mime_type=mime, max_chars=MAX_TEXT_CHARS)
            if text is None:
                try:
                    text = raw.decode("utf-8")
                except UnicodeDecodeError:
                    text = raw.decode("latin-1") if mime.startswith("text/") else ""
        if text.strip():
            parts.append({"type": "input_text", "text": f"--- {label} ---\n{_truncate_text(text)}"})
        else:
            warnings.append(f"{node.name}: no usable text for {mime}.")
    return parts, warnings


def build_selected_files_pointer_list(nodes: List[WorkspaceNode]) -> str:
    """Build a structured pointer list of user-selected files for agent mode.

    The agent uses workspace_read_file(path) to read files it needs.
    No file content is inlined -- only metadata for triage.
    """
    files = [n for n in nodes if n.node_type != "folder"]
    if not files:
        return ""

    lines = [
        f"## User-selected files ({len(files)} file{'s' if len(files) != 1 else ''})",
        "The user selected these files as context for this task. "
        "Use workspace_read_file(path) to read the ones relevant to the request.",
        "",
        "| # | Path | Type | Size | Description |",
        "|---|------|------|------|-------------|",
    ]
    for i, node in enumerate(files, 1):
        mime = (node.mime_type or "").strip()
        ext = mime.split("/")[-1].upper() if mime else "—"
        if node.size_bytes and node.size_bytes > 1024 * 1024:
            size = f"{node.size_bytes / (1024 * 1024):.1f}MB"
        elif node.size_bytes and node.size_bytes > 1024:
            size = f"{node.size_bytes / 1024:.0f}KB"
        elif node.size_bytes:
            size = f"{node.size_bytes}B"
        else:
            size = "—"
        desc = "—"
        if node.metadata_json:
            try:
                meta = json.loads(node.metadata_json)
                desc = meta.get("description") or "—"
            except Exception:
                pass
        if node.node_type == "bookmark":
            path = f"{node.path} -> {node.url or ''}"
        else:
            path = node.path
        lines.append(f"| {i} | {path} | {ext} | {size} | {desc} |")

    return "\n".join(lines)
