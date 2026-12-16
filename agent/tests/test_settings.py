from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import SecretStr

from app.errors import MissingSecretError, SettingsError
from app.settings import (
    SAFE_RELOAD_FIELDS,
    SettingsManager,
    get_settings,
    get_settings_manager,
    load_settings_for_tests,
)


def test_env_overrides_user_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Env vars outrank settings.json by design, so make sure none leak in from the
    # real shell / project .env (e.g. DEFAULT_MODEL=claude-sonnet-4-5).
    for key in ("DEFAULT_MODEL", "FALLBACK_MODEL"):
        monkeypatch.delenv(key, raising=False)
    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    user = data_dir / "settings.json"
    user.write_text(json.dumps({"log_level": "DEBUG", "default_model": "from-file"}), encoding="utf-8")
    env_file = tmp_path / ".env"
    env_file.write_text("LOG_LEVEL=WARNING\nAPP_DB_PASSWORD=x\n", encoding="utf-8")
    settings = load_settings_for_tests(
        env={"LOG_LEVEL": "ERROR", "APP_DB_PASSWORD": "x"},
        user_file=user,
        env_file=env_file,
    )
    assert settings.log_level == "ERROR"
    assert settings.default_model == "from-file"


def test_invalid_log_level_clear_error(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("LOG_LEVEL=VERBOSE\nAPP_DB_PASSWORD=x\n", encoding="utf-8")
    with pytest.raises(SettingsError, match="Invalid settings"):
        load_settings_for_tests(
            env={"LOG_LEVEL": "VERBOSE", "APP_DB_PASSWORD": "x"},
            env_file=env_file,
        )


def test_missing_db_password_on_url() -> None:
    empty = get_settings().model_copy(update={"app_db_password": SecretStr("")})
    with pytest.raises(MissingSecretError, match="APP_DB_PASSWORD"):
        _ = empty.database_url


def test_missing_anthropic_key() -> None:
    empty = get_settings().model_copy(update={"anthropic_api_key": SecretStr("")})
    with pytest.raises(MissingSecretError, match="ANTHROPIC_API_KEY"):
        empty.require_anthropic_api_key()


def test_hot_reload_safe_fields(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    env_file = tmp_path / ".env"
    env_file.write_text("APP_DB_PASSWORD=x\nAPI_TOKEN=t\nLOG_LEVEL=INFO\n", encoding="utf-8")
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    manager = SettingsManager(env_file=env_file, initial_data_dir=data_dir)
    assert manager.settings.log_level == "INFO"
    (data_dir / "settings.json").write_text(json.dumps({"log_level": "DEBUG"}), encoding="utf-8")
    manager.reload_safe()
    assert manager.settings.log_level == "DEBUG"
    assert "log_level" in SAFE_RELOAD_FIELDS


def test_runtime_override_rejects_db_host() -> None:
    mgr = get_settings_manager()
    with pytest.raises(SettingsError, match="require a restart"):
        mgr.apply_runtime_overrides({"app_db_host": "0.0.0.0"})
