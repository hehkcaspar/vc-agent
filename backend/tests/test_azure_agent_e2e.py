"""Run the local FastAPI/agent/tool stack against the real configured Azure endpoint.

All entities, documents and DB rows in this module are synthetic. Set
VC_AGENT_AZURE_TEST_ENV_FILE to the existing, ignored backend/.env file.
"""

from __future__ import annotations

import asyncio
import os
import time
import wave
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import ToolMessage

from app.config import Settings, settings
from app.main import app
from app.services.academic.file_utils import dossier_path
from app.services.academic.scholar_chat import send_chat_turn
from app.services.agent_harness import (
    create_react_portfolio_agent,
    history_to_lc_messages,
    invoke_react_portfolio_agent,
)
from app.services.prompt_assembly import EntityBrief

pytestmark = pytest.mark.e2e_llm


@pytest.fixture
def client(monkeypatch):
    env_file = os.getenv("VC_AGENT_AZURE_TEST_ENV_FILE")
    if not env_file:
        pytest.skip("Set VC_AGENT_AZURE_TEST_ENV_FILE to run live Azure agent tests.")
    config = Settings(_env_file=Path(env_file))
    endpoint = urlsplit(config.AZURE_OPENAI_ENDPOINT)
    assert endpoint.scheme == "https" and config.AZURE_OPENAI_API_KEY, "Azure HTTPS and a configured key are required."
    for field in (
        "AZURE_OPENAI_ENDPOINT",
        "AZURE_OPENAI_API_KEY",
        "AZURE_OPENAI_FAST_DEPLOYMENT",
        "AZURE_OPENAI_REASONING_DEPLOYMENT",
    ):
        monkeypatch.setattr(settings, field, getattr(config, field))
    monkeypatch.setattr(settings, "APP_PASSWORD", "")
    monkeypatch.setattr(settings, "LANGSMITH_TRACING", False)
    monkeypatch.setattr(settings, "CHAT_ENABLE_WEB_SEARCH", True)
    with TestClient(app) as test_client:
        yield test_client


def _pdf(text: str) -> bytes:
    stream = f"BT /F1 14 Tf 30 200 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
    ]
    contents = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(contents))
        contents.extend(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = len(contents)
    contents.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        contents.extend(f"{offset:010d} 00000 n \n".encode())
    contents.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(contents)


def _make_entity(client):
    result = client.post("/entities", json={"name": "Synthetic Azure verification"})
    assert result.status_code == 200
    return result.json()["id"]


def _upload(client, entity_id, path, file_bytes, mime):
    result = client.post(
        f"/entities/{entity_id}/workspace/file",
        params={"path": path},
        files={"file": (path.rsplit("/", 1)[-1], file_bytes, mime)},
    )
    assert result.status_code == 200
    return result.json()["id"]


def _session(client, entity_id):
    result = client.post(f"/entities/{entity_id}/chat/sessions", json={})
    assert result.status_code == 200
    return result.json()["id"]


def test_real_direct_chat_chains_with_a_pdf(client, monkeypatch):
    monkeypatch.setattr(settings, "CHAT_ENABLE_WEB_SEARCH", False)
    entity_id = _make_entity(client)
    node_id = _upload(client, entity_id, "Inbox/anchor.pdf", _pdf("Code word: amber-finch"), "application/pdf")
    session_id = _session(client, entity_id)
    session = f"/entities/{entity_id}/chat/sessions/{session_id}"
    first = _post_direct_chat(client, session, {
        "agent_mode": "one_shot", "text": "Read the PDF and state its code word.", "node_ids": [node_id],
    })
    assert "amber-finch" in first["assistant_message"]["content"].lower()
    second = _post_direct_chat(client, session, {
        "agent_mode": "one_shot", "text": "Repeat just the previous code word.", "node_ids": [],
    })
    assert "amber-finch" in second["assistant_message"]["content"].lower()
    assert client.get(session).json()["session"]["has_chain"]


def test_real_agent_job_reads_pdf_and_persists_a_workspace_file(client):
    entity_id = _make_entity(client)
    node_id = _upload(
        client, entity_id, "Inbox/check.pdf", _pdf("Verification code: violet-otter"),
        "application/pdf",
    )
    session_id = _session(client, entity_id)
    url = f"/entities/{entity_id}/chat/sessions/{session_id}"
    response = client.post(f"{url}/messages", json={
        "agent_mode": "react", "node_ids": [node_id],
        "text": (
            "First call workspace_read_file for Inbox/check.pdf. Use the actual code from that PDF. "
            "Then call workspace_write_file to write a Markdown file at "
            "Deliverables/local-agent-check.md containing the verification code. "
            "Finish by stating the code. Do not use web search for this task."
        ),
    })
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        status = client.get(f"{url}/jobs/{job_id}").json()
        if status["status"] in ("succeeded", "failed", "cancelled"):
            break
        time.sleep(0.5)
    assert status["status"] == "succeeded", status.get("error_message")
    download = client.get(
        f"/entities/{entity_id}/workspace/file",
        params={"path": "Deliverables/local-agent-check.md"},
    )
    assert download.status_code == 200
    assert "violet-otter" in download.text.lower()


def test_real_agent_combines_native_web_search_and_a_function_tool(client):
    entity_id = _make_entity(client)
    agent = create_react_portfolio_agent(
        entity=EntityBrief(entity_id=entity_id, name="Synthetic Azure verification", website=None),
        session_id="synthetic-session", system_prompt_extras="Follow the exact tool instructions.",
        include_web_search=True, tool_allowlist=("web_search", "workspace_get_tree"),
    )
    reply, envelope = invoke_react_portfolio_agent(agent, history_to_lc_messages([], (
        "First use workspace_get_tree for this empty synthetic workspace. "
        "Then use the native web search tool to check NASA's official name for its lunar "
        "program. Include the known program name and an official NASA URL in your reply."
    )))
    assert "artemis" in reply.lower()
    assert any(isinstance(msg, ToolMessage) and msg.name == "workspace_get_tree" for msg in envelope["messages"])
    assert any(
        block.get("type") in {"web_search_call", "server_tool_call", "server_tool_result"}
        and (block.get("name", "web_search") == "web_search")
        for msg in envelope["messages"] for block in getattr(msg, "content_blocks", [])
    )


def test_real_scholar_agent_reads_its_local_dossier(client):
    scholar_id = "synthetic-scholar"
    directory = dossier_path(scholar_id)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "profile.json").write_text(
        '{"name":"Quinn Juniper","research_areas":["synthetic lattice metrology"]}',
        encoding="utf-8",
    )
    reply, response_id = asyncio.run(send_chat_turn(
        scholar_id, "Call read_fact_store and tell me the full name in the scholar's profile.",
    ))
    assert "quinn juniper" in reply.lower()
    assert response_id


def _wait_for_job(client, url, timeout=240):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(url)
        assert response.status_code == 200
        status = response.json()
        if status["status"] in ("succeeded", "failed", "cancelled"):
            return status
        time.sleep(0.75)
    pytest.fail(f"Local job exceeded {timeout}s")


def _post_direct_chat(client, session, payload):
    accepted = client.post(f"{session}/messages", json=payload)
    assert accepted.status_code == 202, accepted.text
    job = _wait_for_job(client, f"{session}/jobs/{accepted.json()['job_id']}")
    assert job["status"] == "succeeded", job.get("error_message")
    return job


def test_real_inbox_classifies_and_routes_a_synthetic_deck(client):
    entity_id = _make_entity(client)
    workspace = f"/entities/{entity_id}/workspace"
    node_id = _upload(
        client, entity_id, "Inbox/Investor pitch.txt",
        b"Investor pitch deck for fictional Cedar Lab. Slide 1: the product is a solar-powered soil probe. Slide 2: early team.",
        "text/plain",
    )
    response = client.post(f"{workspace}/inbox/process")
    assert response.status_code == 202
    result = _wait_for_job(client, f"{workspace}/inbox/process/{response.json()['job_id']}")
    assert result["status"] == "succeeded"
    node = client.get(f"{workspace}/node/{node_id}").json()
    assert node["path"] != "Inbox/Investor pitch.txt"
    assert node["metadata"]["gemini_preprocessed"]["kind"] == "file_lookup"
    assert node["metadata"]["intake_routing"]["status"] == "routed"


@pytest.mark.parametrize("preset_id", ["red_team", "extract_info", "legal_review", "initial_screening", "initial_screening_v2"])
def test_real_agent_presets_persist_deliverables(client, preset_id):
    entity_id = _make_entity(client)
    session = _session(client, entity_id)
    node_id = _upload(
        client, entity_id, "Inbox/Synthetic financing and company brief.txt",
        (
            "This is a fictional test fixture. Cedar Probe Labs builds solar soil sensors for vineyards. "
            "Quinn Juniper founded it in 2024. Its only execution evidence is three paid pilot vineyards. "
            "Its unsigned post-money SAFE lists an investment of USD 100,000 and a USD 8,000,000 cap. "
            "There is no discount, no maturity date, and no signed financing record. "
            "The risk is seasonal installation and limited calibration data."
        ).encode(),
        "text/plain",
    )
    response = client.post(f"/entities/{entity_id}/chat/presets/{preset_id}/run", json={
        "agent_mode": "react", "session_id": session, "node_ids": [node_id],
    })
    assert response.status_code == 202
    url = f"/entities/{entity_id}/chat/sessions/{session}"
    status = _wait_for_job(client, f"{url}/jobs/{response.json()['job_id']}", timeout=360)
    assert status["status"] == "succeeded", status.get("error_message")
    messages = client.get(url).json()["messages"]
    assert any(item["role"] == "assistant" and item["content"].strip() for item in messages)

    def files(nodes):
        for node in nodes:
            if node["node_type"] == "file":
                yield node
            yield from files(node.get("children") or ())

    tree = client.get(f"/entities/{entity_id}/workspace/tree")
    assert tree.status_code == 200
    outputs = list(files(tree.json()))
    if preset_id == "extract_info":
        assert any(node["name"] == "Company Profile.json" for node in outputs)
    elif preset_id == "legal_review":
        assert any(node["name"] == "Legal Review.json" for node in outputs)
    else:
        assert any(node["path"].startswith("Deliverables/") for node in outputs)
    if preset_id == "initial_screening_v2":
        trace = status.get("tool_trace") or {}
        assert {item["id"] for item in trace.get("v2_sections") or []} == {
            "team", "market", "product_tech", "business_model", "funding_traction",
        }
        assert all(item["ok"] for item in trace["v2_sections"])


def test_real_grounded_schema_keeps_consulted_web_sources(client):
    from pydantic import BaseModel
    from app.services.research_llm import grounded_structured

    class Program(BaseModel):
        name: str
        official_url: str

    result, urls = asyncio.run(grounded_structured(
        "Use the required web search tool. What is the program name of NASA's Artemis lunar program? "
        "Return its name and plain URL from an official NASA page.",
        Program,
    ))
    assert "artemis" in result.name.lower()
    assert result.official_url in urls


def test_real_audio_attachment_is_transcribed_before_chat(client, monkeypatch):
    audio_file = os.getenv("VC_AGENT_AZURE_TEST_AUDIO_FILE")
    endpoint = os.getenv("VC_AGENT_AZURE_TEST_AUDIO_ENDPOINT")
    if not audio_file or not endpoint:
        pytest.skip("Set the local synthetic audio fixture and Azure audio endpoint.")
    # The audio service uses its separate Azure resource and Entra credentials.
    with wave.open(audio_file) as recording:
        assert recording.getnframes() > 0, "The synthetic audio fixture contains no audio frames."
    monkeypatch.setattr(settings, "AZURE_OPENAI_AUDIO_ENDPOINT", endpoint)
    entity_id = _make_entity(client)
    session = _session(client, entity_id)
    node_id = _upload(client, entity_id, "Inbox/synthetic-audio.wav", Path(audio_file).read_bytes(), "audio/wav")
    response = _post_direct_chat(client, f"/entities/{entity_id}/chat/sessions/{session}", {
        "agent_mode": "one_shot", "node_ids": [node_id],
        "text": "What is the exact two-word verification code in the recording? Omit the words introducing it.",
    })
    assert response["warnings"] == []
    answer = response["assistant_message"]["content"].lower()
    assert "cobalt" in answer and "sparrow" in answer
