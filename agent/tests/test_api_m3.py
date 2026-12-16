from __future__ import annotations

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import create_app
from app.services.idempotency import clear as clear_idempotency
from app.settings import get_settings, reset_settings_manager


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    clear_idempotency()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "hello.txt").write_text("hi", encoding="utf-8")
    settings = get_settings().model_copy(
        update={
            "api_token": get_settings().api_token,
            "workspace_roots": str(workspace.resolve()),
            "rate_limit_per_minute": 1000,
        }
    )
    from pydantic import SecretStr
    from app.settings import SettingsManager

    mgr = SettingsManager.__new__(SettingsManager)
    mgr._env_file = None
    mgr._settings = settings.model_copy(
        update={
            "api_token": SecretStr("test-api-token"),
            "workspace_roots": str(workspace.resolve()),
            "rate_limit_per_minute": 1000,
            "max_request_bytes": 1_000_000,
        }
    )
    reset_settings_manager(mgr)
    return create_app(), workspace


@pytest.mark.asyncio
async def test_health_and_auth(app) -> None:
    application, _ = app
    transport = ASGITransport(app=application)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        ok = await client.get("/v1/health")
        assert ok.status_code == 200
        denied = await client.get("/v1/notes/x")
        assert denied.status_code == 401
        still = await client.get(
            "/v1/notes/x", headers={"Authorization": "Bearer wrong"}
        )
        assert still.status_code == 401


@pytest.mark.asyncio
async def test_files_workspace_boundary(app) -> None:
    application, workspace = app
    transport = ASGITransport(app=application)
    headers = {"Authorization": "Bearer test-api-token"}
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        allowed = await client.post(
            "/v1/files/read",
            headers=headers,
            json={"path": str(workspace / "hello.txt")},
        )
        assert allowed.status_code == 200
        assert allowed.json()["content"] == "hi"

        outside = await client.post(
            "/v1/files/read",
            headers=headers,
            json={"path": str(workspace.parent / "secret.txt")},
        )
        assert outside.status_code == 403
