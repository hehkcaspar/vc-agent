import hashlib
import io
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.services import workspace_uploads


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "SCHEDULERS_ENABLED", False)
    monkeypatch.setattr(workspace_uploads, "CHUNK_BYTES", 64)
    with TestClient(app) as test_client:
        yield test_client


def new_workspace(client):
    entity = client.post("/entities", json={"name": "Chunked workspace test"}).json()
    return f"/entities/{entity['id']}/workspace"


def start(client, workspace, data, destination, kind="file"):
    response = client.post(f"{workspace}/uploads", json={
        "kind": kind, "destination": destination, "size": len(data),
    })
    assert response.status_code == 201
    return f"{workspace}/uploads/{response.json()['id']}"


def send(client, session, offset, data):
    return client.put(f"{session}/chunks", params={"offset": offset}, content=data)


def finish(client, session):
    assert client.post(f"{session}/complete").status_code == 202
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        result = client.get(session).json()
        if result["status"] in ("succeeded", "failed"):
            return result
        time.sleep(0.02)
    pytest.fail("Workspace upload did not finish")


def send_all(client, session, data):
    for offset in range(0, len(data), workspace_uploads.CHUNK_BYTES):
        part = data[offset:offset + workspace_uploads.CHUNK_BYTES]
        assert send(client, session, offset, part).json()["offset"] == offset + len(part)


def test_chunked_upload_retries_publish_once_and_keep_versions(client):
    workspace = new_workspace(client)
    other = new_workspace(client)
    data = b"first chunk" * 8
    session = start(client, workspace, data, "Inbox/CON.pdf")
    empty = client.get(f"{workspace}/file", params={"path": "Inbox/CON.pdf"})
    assert empty.status_code == 404
    assert client.get(other + "/" + session.split("/", 4)[-1]).status_code == 404
    assert send(client, session, 1, b"next").status_code == 409
    assert send(client, session, 0, b"x" * 65).status_code == 413
    assert client.post(f"{session}/complete").status_code == 409

    first = data[:64]
    assert send(client, session, 0, first).json()["offset"] == 64
    assert send(client, session, 0, first).json()["offset"] == 64
    assert send(client, session, 0, b"changed").status_code == 409
    assert send(client, session, 64, data[64:]).json()["offset"] == len(data)
    first_result = finish(client, session)
    assert first_result["status"] == "succeeded"
    node = first_result["result"]
    assert finish(client, session)["result"] == node
    assert node["name"] == "CON.pdf"
    assert node["checksum"] == hashlib.sha256(data).hexdigest()

    replacement = b"updated" * 22
    second_session = start(client, workspace, replacement, "Inbox/CON.pdf")
    send_all(client, second_session, replacement)
    updated = finish(client, second_session)["result"]
    assert updated["id"] == node["id"]
    assert updated["version"] == 2
    assert client.get(f"{workspace}/file/{node['id']}").content == replacement
    assert client.get(f"{workspace}/file/{node['id']}/versions/1").content == data


def test_cancelled_upload_and_declared_limit(client, monkeypatch):
    workspace = new_workspace(client)
    monkeypatch.setattr(settings, "WORKSPACE_MAX_FILE_BYTES", 4)
    assert client.post(f"{workspace}/uploads", json={
        "kind": "file", "destination": "Inbox/too-big", "size": 5,
    }).status_code == 413
    session = start(client, workspace, b"text", "Inbox/cancelled.txt")
    assert send(client, session, 0, b"te").status_code == 200
    assert client.delete(session).status_code == 204
    assert client.get(session).status_code == 404
    assert client.get(f"{workspace}/file", params={"path": "Inbox/cancelled.txt"}).status_code == 404


def test_chunked_and_multipart_zip_share_unpacking_and_path_checks(client):
    workspace = new_workspace(client)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as stream:
        stream.writestr("Cedar/slides.txt", b"staging fixture" * 40)
        stream.writestr("Cedar/notes/appendix.txt", b"appendix")
    data = archive.getvalue()
    session = start(client, workspace, data, "deck.zip", "zip")
    send_all(client, session, data)
    result = finish(client, session)["result"]
    assert result["base_path"] == "Inbox/Cedar"
    assert result["uploaded"] == 2
    check = client.get(f"{workspace}/file", params={"path": "Inbox/Cedar/notes/appendix.txt"})
    assert check.content == b"appendix"

    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as stream:
        stream.writestr(r"..\escape.txt", b"blocked")
    invalid = client.post(f"{workspace}/upload-zip", files={
        "file": ("bad.zip", archive.getvalue(), "application/zip")
    })
    assert invalid.status_code == 400
