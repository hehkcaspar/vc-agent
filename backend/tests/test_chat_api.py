"""Chat API smoke tests with Azure Responses calls mocked."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app


async def _stub_response(**kwargs):
    output = json.dumps({"company_name": {"value": "StubCo", "confidence": "high"}, "founders": []}) if kwargs.get("json_object") else "Assistant stub reply."
    return SimpleNamespace(output_text=output, id="resp_test", model="test-deployment")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr("app.routers.chat.run_chat_response", _stub_response)
    with TestClient(app) as c:
        yield c


def _completed_chat(client: TestClient, session_url: str, accepted):
    assert accepted.status_code == 202, accepted.text
    job_url = f"{session_url}/jobs/{accepted.json()['job_id']}"
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        result = client.get(job_url)
        assert result.status_code == 200
        job = result.json()
        if job["status"] in {"succeeded", "failed", "cancelled"}:
            assert job["status"] == "succeeded", job
            return job
        time.sleep(0.02)
    pytest.fail("Chat job did not reach a terminal state")


def test_post_message_deep_agent_override_off_uses_direct(
    client: TestClient, monkeypatch
):
    """Client can force direct Responses even when server default is harness."""
    r = client.post("/entities", json={"name": "Override Co"})
    entity_id = r.json()["id"]
    r = client.post(f"/entities/{entity_id}/chat/sessions", json={})
    session_id = r.json()["id"]
    r = client.post(
        f"/entities/{entity_id}/chat/sessions/{session_id}/messages",
        json={
            "text": "Hi",
            "node_ids": [],
            "use_deep_agent": False,
        },
    )
    body = _completed_chat(client, f"/entities/{entity_id}/chat/sessions/{session_id}", r)
    assert body["assistant_message"]["content"] == "Assistant stub reply."


def test_direct_chat_returns_while_running_and_can_be_cancelled(client, monkeypatch):
    async def wait_for_cancellation(**_kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr("app.routers.chat.run_chat_response", wait_for_cancellation)
    entity_id = client.post("/entities", json={"name": "Queued chat"}).json()["id"]
    sessions = f"/entities/{entity_id}/chat/sessions"
    session_id = client.post(sessions, json={}).json()["id"]
    session = f"{sessions}/{session_id}"
    payload = {"text": "Run a long analysis", "agent_mode": "one_shot"}
    accepted = client.post(f"{session}/messages", json=payload)
    assert accepted.status_code == 202
    job_id = accepted.json()["job_id"]
    detail = client.get(session).json()
    assert detail["active_job_id"] == job_id
    assert [m["role"] for m in detail["messages"]] == ["user"]
    assert client.post(f"{session}/messages", json=payload).status_code == 409
    assert client.post(f"{session}/jobs/{job_id}/cancel").json()["cancelled"]
    assert client.get(f"{session}/jobs/{job_id}").json()["status"] == "cancelled"
    assert client.get(session).json()["active_job_id"] is None


def test_post_message_deep_agent_override_on_uses_harness(
    client: TestClient, monkeypatch
):
    """Client `use_deep_agent=True` routes to the react harness (202 + job)."""
    monkeypatch.setattr(settings, "CHAT_DEFAULT_AGENT_MODE", "one_shot")

    monkeypatch.setattr(
        "app.routers.chat.create_react_portfolio_agent",
        lambda **kw: object(),
    )
    monkeypatch.setattr(
        "app.routers.chat.invoke_react_portfolio_agent",
        lambda agent, lc, on_status=None, recursion_limit=None: (
            "Harness from override",
            {"messages": []},
        ),
    )
    r = client.post("/entities", json={"name": "Override Harness Co"})
    entity_id = r.json()["id"]
    r = client.post(f"/entities/{entity_id}/chat/sessions", json={})
    session_id = r.json()["id"]
    r = client.post(
        f"/entities/{entity_id}/chat/sessions/{session_id}/messages",
        json={
            "text": "Hi",
            "node_ids": [],
            "use_deep_agent": True,
        },
    )
    assert r.status_code == 202
    accepted = r.json()
    job_id = accepted["job_id"]
    st = {"status": "pending"}
    for _ in range(100):
        jr = client.get(
            f"/entities/{entity_id}/chat/sessions/{session_id}/jobs/{job_id}"
        )
        assert jr.status_code == 200
        st = jr.json()
        if st["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.02)
    assert st["status"] == "succeeded", st
    assert st["assistant_message"]["content"] == "Harness from override"


def test_post_message_uses_deep_agent_when_enabled(client: TestClient, monkeypatch):
    """Server-default react mode dispatches 202 + react harness."""
    monkeypatch.setattr(settings, "CHAT_DEFAULT_AGENT_MODE", "react")

    monkeypatch.setattr(
        "app.routers.chat.create_react_portfolio_agent",
        lambda **kw: object(),
    )
    monkeypatch.setattr(
        "app.routers.chat.invoke_react_portfolio_agent",
        lambda agent, lc, on_status=None, recursion_limit=None: (
            "Harness reply",
            {"messages": []},
        ),
    )
    r = client.post("/entities", json={"name": "Deep Co"})
    assert r.status_code == 200
    entity_id = r.json()["id"]
    r = client.post(f"/entities/{entity_id}/chat/sessions", json={})
    session_id = r.json()["id"]
    r = client.post(
        f"/entities/{entity_id}/chat/sessions/{session_id}/messages",
        json={"text": "Hi", "node_ids": [], },
    )
    assert r.status_code == 202
    accepted = r.json()
    job_id = accepted["job_id"]
    assert accepted["user_message"]["role"] == "user"
    st = {"status": "pending"}
    for _ in range(100):
        jr = client.get(
            f"/entities/{entity_id}/chat/sessions/{session_id}/jobs/{job_id}"
        )
        assert jr.status_code == 200
        st = jr.json()
        if st["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.02)
    assert st["status"] == "succeeded", st
    assert st["assistant_message"]["content"] == "Harness reply"
    assert st.get("run_id")
    assert st.get("tool_trace")


def test_chat_session_flow(client: TestClient):
    r = client.post("/entities", json={"name": "Acme Corp", "website": "https://acme.test"})
    assert r.status_code == 200
    entity_id = r.json()["id"]

    r = client.get(f"/entities/{entity_id}/chat/presets")
    assert r.status_code == 200
    presets = r.json()
    assert any(p["id"] == "red_team" for p in presets)
    assert any(p["id"] == "extract_info" for p in presets)

    r = client.post(f"/entities/{entity_id}/chat/sessions", json={})
    assert r.status_code == 200
    session_id = r.json()["id"]

    r = client.get(f"/entities/{entity_id}/chat/sessions")
    assert r.status_code == 200
    assert len(r.json()) >= 1

    r = client.get(f"/entities/{entity_id}/chat/sessions/{session_id}")
    assert r.status_code == 200
    detail = r.json()
    assert detail["session"]["id"] == session_id
    assert detail["messages"] == []

    r = client.post(
        f"/entities/{entity_id}/chat/sessions/{session_id}/messages",
        json={"text": "Hello", "node_ids": [], },
    )
    body = _completed_chat(client, f"/entities/{entity_id}/chat/sessions/{session_id}", r)
    assert "assistant_message" in body
    assert body["assistant_message"]["role"] == "assistant"

    r = client.get(f"/entities/{entity_id}/chat/sessions/{session_id}")
    assert len(r.json()["messages"]) == 2


def test_preset_run_creates_deliverable(client: TestClient, monkeypatch):
    monkeypatch.setattr(
        "app.routers.chat.run_chat_response",
        AsyncMock(return_value=SimpleNamespace(output_text="# Red team report\n\nStub markdown.")),
    )
    r = client.post("/entities", json={"name": "Beta Inc"})
    entity_id = r.json()["id"]

    r = client.post(
        f"/entities/{entity_id}/chat/presets/red_team/run",
        json={"node_ids": []},
    )
    assert r.status_code == 200
    nid = r.json()["node_id"]
    assert uuid.UUID(nid).version == 4

    node = client.get(f"/entities/{entity_id}/workspace/node/{nid}").json()
    assert "risk_analyze" in node["name"]
    assert node["path"].startswith("Deliverables/")


def test_preset_run_session_message_is_deliverable_card(client: TestClient, monkeypatch):
    monkeypatch.setattr(
        "app.routers.chat.run_chat_response",
        AsyncMock(return_value=SimpleNamespace(output_text="# Report\n\nShort.")),
    )
    r = client.post("/entities", json={"name": "Gamma LLC"})
    entity_id = r.json()["id"]
    r = client.post(f"/entities/{entity_id}/chat/sessions", json={})
    session_id = r.json()["id"]

    r = client.post(
        f"/entities/{entity_id}/chat/presets/red_team/run",
        json={"node_ids": [], "session_id": session_id},
    )
    assert r.status_code == 200
    nid = r.json()["node_id"]

    detail = client.get(f"/entities/{entity_id}/chat/sessions/{session_id}").json()
    msgs = detail["messages"]
    assert len(msgs) == 1
    data = json.loads(msgs[0]["content"])
    assert data["_vc_chat"] == "artifact_card"
    assert data["node_id"] == nid
    assert data["preset_label"] == "Red team diligence"


def test_workspace_file_upload_and_download(client: TestClient):
    import io as _io
    r = client.post("/entities", json={"name": "Epsilon Co"})
    entity_id = r.json()["id"]

    files = {"file": ("data.json", _io.BytesIO(b'{"a": 1}'), "application/json")}
    r = client.post(
        f"/entities/{entity_id}/workspace/file?path=Inbox/data.json",
        files=files,
    )
    assert r.status_code == 200
    nid = r.json()["id"]

    r = client.get(f"/entities/{entity_id}/workspace/file/{nid}")
    assert r.status_code == 200
    body = json.loads(r.content)
    assert body["a"] == 1


def test_extract_info_preset_requires_session_id(client: TestClient):
    """extract_info is force-routed to react mode, which requires a session."""
    r = client.post(
        "/entities",
        json={"name": "Delta LLC", "website": "https://delta.test"},
    )
    entity_id = r.json()["id"]

    r = client.post(
        f"/entities/{entity_id}/chat/presets/extract_info/run",
        json={"node_ids": []},
    )
    assert r.status_code == 400
    assert "session_id" in r.json().get("detail", "")


def test_extract_info_preset_creates_json_deliverable(
    client: TestClient, monkeypatch,
):
    """End-to-end: react harness emits JSON reply → server salvages it into
    ``Company Profile.json`` and syncs to ``Entity.metadata_json``."""
    stub_payload = json.dumps(
        {
            "company_name": {"value": "StubCo", "confidence": "high"},
            "founders": [],
        }
    )

    monkeypatch.setattr(
        "app.routers.chat.create_react_portfolio_agent",
        lambda **kw: object(),
    )
    monkeypatch.setattr(
        "app.routers.chat.invoke_react_portfolio_agent",
        lambda agent, lc, on_status=None, recursion_limit=None: (
            stub_payload,
            {"messages": []},
        ),
    )

    r = client.post(
        "/entities",
        json={"name": "Delta LLC", "website": "https://delta.test"},
    )
    entity_id = r.json()["id"]
    r = client.post(f"/entities/{entity_id}/chat/sessions", json={})
    session_id = r.json()["id"]

    r = client.post(
        f"/entities/{entity_id}/chat/presets/extract_info/run",
        json={"node_ids": [], "session_id": session_id},
    )
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]

    st = {"status": "pending"}
    for _ in range(200):
        jr = client.get(
            f"/entities/{entity_id}/chat/sessions/{session_id}/jobs/{job_id}"
        )
        assert jr.status_code == 200
        st = jr.json()
        if st["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.02)
    assert st["status"] == "succeeded", st

    detail = client.get(
        f"/entities/{entity_id}/chat/sessions/{session_id}"
    ).json()
    assistant = [m for m in detail["messages"] if m["role"] == "assistant"]
    assert assistant, detail
    card = json.loads(assistant[-1]["content"])
    assert card["_vc_chat"] == "artifact_card"
    nid = card["node_id"]

    node = client.get(f"/entities/{entity_id}/workspace/node/{nid}").json()
    assert node["name"] == "Company Profile.json"

    r = client.get(f"/entities/{entity_id}/workspace/file/{nid}")
    assert r.status_code == 200
    parsed = json.loads(r.content)
    assert parsed["company_name"]["value"] == "StubCo"


def test_startup_clears_legacy_provider_chain_but_keeps_messages():
    from sqlalchemy import text
    from app.database import sync_engine

    with TestClient(app) as test_client:
        entity_id = test_client.post("/entities", json={"name": "Previously stored chat"}).json()["id"]
        url = f"/entities/{entity_id}/chat/sessions"
        session_id = test_client.post(url, json={"title": "Retained history"}).json()["id"]
        with sync_engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO conversation_messages (id, session_id, role, content, created_at) "
                "VALUES (:id, :session, 'user', 'Retain this earlier turn', CURRENT_TIMESTAMP)"
            ), {"id": uuid.uuid4().hex, "session": session_id})
            connection.execute(text(
                "UPDATE conversation_sessions SET last_response_id = 'gemini-legacy-id' WHERE id = :id"
            ), {"id": session_id})
            connection.execute(text(
                "ALTER TABLE conversation_sessions RENAME COLUMN last_response_id TO last_gemini_interaction_id"
            ))
            connection.execute(text(
                "ALTER TABLE conversation_sessions RENAME COLUMN last_response_at TO last_gemini_interaction_at"
            ))
    with TestClient(app) as test_client:
        detail = test_client.get(f"{url}/{session_id}").json()
        assert detail["session"]["title"] == "Retained history"
        assert detail["session"]["has_chain"] is False
        assert detail["messages"][0]["content"] == "Retain this earlier turn"
    with sync_engine.connect() as connection:
        response_id = connection.execute(text(
            "SELECT last_response_id FROM conversation_sessions WHERE id = :id"
        ), {"id": session_id}).scalar_one()
    assert response_id is None
