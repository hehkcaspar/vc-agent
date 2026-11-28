from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from app.config import Settings, settings
from app.database import SyncSessionLocal
from app.main import app
from app.models import WorkspaceNode


@pytest.mark.parametrize("tls_param", ["ssl", "sslmode"])
def test_postgres_tls_uses_the_driver_specific_option(tls_param):
    url = f"postgresql+asyncpg://vc:fake%40password@db:5432/portfolio?{tls_param}=require&application_name=vc"
    config = Settings(DATABASE_URL=url, ACADEMIC_DATABASE_URL=url.replace("/portfolio", "/academic"))
    for async_url, sync_url in (
        (config.database_url_async, config.database_url_sync),
        (config.academic_database_url_async, config.academic_database_url_sync),
    ):
        for raw, driver, param in (
            (async_url, "postgresql+asyncpg", "ssl"),
            (sync_url, "postgresql+psycopg", "sslmode"),
        ):
            parsed = make_url(raw)
            assert parsed.drivername == driver
            assert parsed.password == "fake@password"
            assert parsed.query == {param: "require", "application_name": "vc"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "SCHEDULERS_ENABLED", False)

    def unexpected_scheduler():
        pytest.fail("Disabled scheduler was constructed")

    monkeypatch.setattr(
        "app.services.academic.heartbeat.HeartbeatScheduler", unexpected_scheduler
    )
    monkeypatch.setattr(
        "app.services.portfolio.news_scheduler.PortfolioNewsScheduler", unexpected_scheduler
    )
    with TestClient(app) as test_client:
        yield test_client


def test_workspace_upload_keeps_display_name_and_safe_blob_on_overwrite(client):
    entity = client.post("/entities", json={"name": "SMB names"}).json()
    workspace = f"/entities/{entity['id']}/workspace"
    name = 'CON.pdf? '
    for version, content in enumerate((b"original", b"replacement"), start=1):
        result = client.post(
            f"{workspace}/file", params={"path": f"Inbox/{name}"},
            files={"file": ("upload.pdf", content, "application/pdf")},
        )
        assert result.status_code == 200
        node = result.json()
        assert node["name"] == name
        assert node["version"] == version

    with SyncSessionLocal() as db:
        stored = db.get(WorkspaceNode, node["id"])
        assert Path(stored.storage_key).name == "_CON.pdf_"
    assert client.get(f"{workspace}/file/{node['id']}").content == b"replacement"
    assert client.get(f"{workspace}/file/{node['id']}/versions/1").content == b"original"


def test_direct_upload_enforces_per_file_limit(client, monkeypatch):
    monkeypatch.setattr(settings, "WORKSPACE_MAX_FILE_BYTES", 3)
    entity = client.post("/entities", json={"name": "Bounded uploads"}).json()
    workspace = f"/entities/{entity['id']}/workspace"

    too_big = ("too-big.txt", b"large", "text/plain")
    result = client.post(
        f"{workspace}/file", params={"path": "Inbox/too-big.txt"}, files={"file": too_big}
    )
    assert result.status_code == 413

    result = client.post(
        f"{workspace}/upload",
        files=[("files", too_big), ("files", ("folder/ok.txt", b"ok", "text/plain"))],
    )
    assert result.status_code == 200
    body = result.json()
    assert body["uploaded"] == 1
    assert "error" in body["results"][0]
    assert body["results"][1]["path"] == "Inbox/folder/ok.txt"
