from __future__ import annotations

import os
from pathlib import Path

import pytest
from dotenv import load_dotenv
from pydantic import SecretStr

from app.observability import reset_observability, start_run
from app.settings import SettingsManager, reset_settings_manager

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)


@pytest.fixture(autouse=True)
def _isolate_globals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    reset_settings_manager()
    reset_observability()

    db_password = os.environ.get("APP_DB_PASSWORD") or "test-db-secret"
    db_name = os.environ.get("APP_DB_NAME") or "app_dev"
    db_user = os.environ.get("APP_DB_USER") or "app_user"
    db_host = os.environ.get("APP_DB_HOST") or "127.0.0.1"
    db_port = os.environ.get("APP_DB_PORT") or "5432"

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                f"APP_DB_PASSWORD={db_password}",
                f"APP_DB_NAME={db_name}",
                f"APP_DB_USER={db_user}",
                f"APP_DB_HOST={db_host}",
                f"APP_DB_PORT={db_port}",
                "API_TOKEN=test-api-token",
                "ANTHROPIC_API_KEY=test-anthropic-key",
                f"DATA_DIR={data_dir.as_posix()}",
                "LOG_LEVEL=INFO",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith("APP_") or key in {
            "API_TOKEN",
            "ANTHROPIC_API_KEY",
            "DATA_DIR",
            "LOG_LEVEL",
            "DEFAULT_MODEL",
            "FALLBACK_MODEL",
        }:
            monkeypatch.delenv(key, raising=False)

    manager = SettingsManager(env_file=env_file, initial_data_dir=data_dir)
    manager._settings = manager.settings.model_copy(
        update={
            "app_db_password": SecretStr(db_password),
            "app_db_name": db_name,
            "app_db_user": db_user,
            "app_db_host": db_host,
            "app_db_port": int(db_port),
            "api_token": SecretStr("test-api-token"),
            "anthropic_api_key": SecretStr("test-anthropic-key"),
            "data_dir": data_dir,
        }
    )
    reset_settings_manager(manager)
    start_run(manager.settings)
    yield
    reset_settings_manager()
    reset_observability()
