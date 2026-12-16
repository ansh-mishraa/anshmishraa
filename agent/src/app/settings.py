from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.errors import MissingSecretError, SettingsError

SAFE_RELOAD_FIELDS = frozenset(
    {
        "log_level",
        "default_model",
        "fallback_model",
        "retention_days_notes",
        "retention_days_tasks",
        "retention_days_messages",
        "retention_days_trash",
        "rate_limit_per_minute",
        "max_request_bytes",
        "hook_command",
        "max_concurrent_jobs",
        "job_poll_interval_ms",
        "cache_ttl_seconds",
        "llm_max_retries",
        "llm_retry_wait_ms",
        "llm_fallback_order",
        "llm_fallback_on",
        "llm_context_max_chars",
        "rag_top_k",
        "rag_min_similarity",
        "rag_max_sensitivity",
        "job_lock_timeout_s",
        "agent_max_revisions",
        "agent_node_retries",
        "agent_retry_wait_ms",
        "memory_half_life_days",
        "memory_min_confidence",
        "memory_conflict_gap",
        "memory_inject",
        "memory_auto_learn",
    }
)
RESTART_REQUIRED_FIELDS = frozenset(
    {
        "app_db_host",
        "app_db_port",
        "app_db_name",
        "app_db_user",
        "app_db_password",
        "api_token",
        "anthropic_api_key",
        "data_dir",
    }
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls,
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        return (
            env_settings,
            dotenv_settings,
            init_settings,
            file_secret_settings,
        )

    app_db_host: str = "127.0.0.1"
    app_db_port: int = 5432
    app_db_name: str = "app_dev"
    app_db_user: str = "app_user"
    app_db_password: SecretStr = SecretStr("")

    api_token: SecretStr = SecretStr("")
    data_dir: Path = Path("./data")

    anthropic_api_key: SecretStr = SecretStr("")

    log_level: str = "INFO"
    default_model: str = "claude-sonnet-4-5"
    fallback_model: str = "claude-haiku-4-5"

    retention_days_notes: int = 730
    retention_days_tasks: int = 365
    retention_days_messages: int = 730
    retention_days_trash: int = 30  # soft-deleted items are purged for good after this long

    api_host: str = "127.0.0.1"
    api_port: int = 8000
    workspace_roots: str = ""
    rate_limit_per_minute: int = 120
    max_request_bytes: int = 1_000_000
    hook_command: str = ""

    # M5 LLM gateway (user-tunable; not hardcoded in source only)
    llm_max_retries: int = 2
    llm_retry_wait_ms: int = 500
    # comma-separated model ids tried after the primary; empty = just fallback_model
    llm_fallback_order: str = ""
    # error kinds that trigger retry / moving to the next model
    llm_fallback_on: str = "rate_limit,timeout,overloaded,server_error,unavailable"
    llm_context_max_chars: int = 12000

    # M6 knowledge / RAG
    # The access boundary is the M3 one: only folders inside WORKSPACE_ROOTS can be indexed/served.
    # Folder names never indexed/served even inside an allowed root (comma-separated).
    knowledge_denied_dirs: str = "accountant,journal,workspace-old"
    # "fastembed" = real local ONNX model (one-time download, then offline); "hash" = offline/test.
    # Must output 384 dims: all-MiniLM-L6-v2 (English) or paraphrase-multilingual-MiniLM-L12-v2 (Hindi+English).
    embedding_backend: str = "fastembed"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    rag_chunk_chars: int = 1200
    rag_chunk_overlap: int = 150
    rag_top_k: int = 6
    rag_candidates: int = 20
    rag_min_similarity: float = 0.35  # MiniLM cosine: related ~0.4-0.7, unrelated ~0-0.2
    # highest sensitivity label an answer may draw on: Public < Internal < Confidential < Restricted
    rag_max_sensitivity: str = "Confidential"

    # M7 agent runs and long-term memory
    agent_max_revisions: int = 2  # hard cap on self-check critique/revise rounds
    agent_node_retries: int = 3  # tries per step for temporary failures (rate limit, timeout)
    agent_retry_wait_ms: int = 300
    memory_half_life_days: int = 90  # unconfirmed facts lose half their confidence this often
    memory_min_confidence: float = 0.25  # below this (after decay) a fact is dropped
    memory_conflict_gap: float = 0.2  # auto-resolve a conflict only if confidences differ this much
    memory_inject: bool = True  # show relevant memories to every assistant
    memory_auto_learn: bool = False  # learn from every user message (costs one extra model call)

    # M4 jobs / streaming / uploads
    max_concurrent_jobs: int = 2
    job_poll_interval_ms: int = 500
    job_max_attempts: int = 5
    # a "running" job whose lock is older than this is treated as crashed and re-claimed
    job_lock_timeout_s: int = 600
    cache_ttl_seconds: int = 30
    upload_chunk_bytes: int = 256_000
    upload_max_bytes: int = 50_000_000

    def workspace_root_list(self) -> list[Path]:
        raw = [p.strip() for p in self.workspace_roots.split(";") if p.strip()]
        return [Path(p).expanduser().resolve() for p in raw]

    @field_validator("log_level")
    @classmethod
    def _valid_log_level(cls, value: str) -> str:
        allowed = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
        upper = value.upper()
        if upper not in allowed:
            raise ValueError(f"log_level must be one of {sorted(allowed)}, got {value!r}")
        return upper

    @field_validator("app_db_port")
    @classmethod
    def _valid_port(cls, value: int) -> int:
        if not 1 <= value <= 65535:
            raise ValueError(f"app_db_port must be 1..65535, got {value}")
        return value

    @property
    def database_url(self) -> str:
        password = self.app_db_password.get_secret_value()
        if not password:
            raise MissingSecretError(
                "APP_DB_PASSWORD is missing. Set it in .env before connecting to Postgres."
            )
        return (
            f"postgresql+asyncpg://{self.app_db_user}:{password}"
            f"@{self.app_db_host}:{self.app_db_port}/{self.app_db_name}"
        )

    def require_api_token(self) -> str:
        token = self.api_token.get_secret_value()
        if not token:
            raise MissingSecretError("API_TOKEN is missing. Set it in .env.")
        return token

    def require_anthropic_api_key(self) -> str:
        key = self.anthropic_api_key.get_secret_value()
        if not key:
            raise MissingSecretError(
                "ANTHROPIC_API_KEY is missing. Set it in .env before calling the LLM."
            )
        return key

    def secret_values(self) -> list[str]:
        values = [
            self.app_db_password.get_secret_value(),
            self.api_token.get_secret_value(),
            self.anthropic_api_key.get_secret_value(),
        ]
        return [v for v in values if v]


def _read_user_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SettingsError(f"Invalid JSON in settings file {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise SettingsError(f"Settings file {path} must contain a JSON object")
    return raw


def _build_settings(
    *,
    env_file: Path | None = None,
    user_file: Path | None = None,
    overrides: dict[str, Any] | None = None,
) -> Settings:
    file_data = _read_user_file(user_file) if user_file else {}
    merged: dict[str, Any] = {**file_data, **(overrides or {})}
    try:
        if env_file is not None:
            return Settings(_env_file=env_file, **merged)
        return Settings(**merged)
    except ValidationError as exc:
        raise SettingsError(_format_validation(exc)) from exc


def _format_validation(exc: ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(x) for x in err.get("loc", ()))
        parts.append(f"{loc}: {err.get('msg', 'invalid')}")
    return "Invalid settings — " + "; ".join(parts)


class SettingsManager:
    def __init__(
        self,
        *,
        env_file: Path | None = Path(".env"),
        initial_data_dir: Path | None = None,
    ) -> None:
        self._env_file = env_file
        bootstrap = _build_settings(env_file=env_file)
        data_dir = initial_data_dir or bootstrap.data_dir
        user_file = data_dir / "settings.json"
        self._settings = _build_settings(env_file=env_file, user_file=user_file)
        if initial_data_dir is not None:
            self._settings = self._settings.model_copy(update={"data_dir": initial_data_dir})

    @property
    def settings(self) -> Settings:
        return self._settings

    def reload_safe(self) -> Settings:
        user_file = self._settings.data_dir / "settings.json"
        file_data = _read_user_file(user_file)
        updates = {k: v for k, v in file_data.items() if k in SAFE_RELOAD_FIELDS}
        if not updates:
            return self._settings
        try:
            self._settings = self._settings.model_copy(update=updates)
        except ValidationError as exc:
            raise SettingsError(_format_validation(exc)) from exc
        return self._settings

    def apply_runtime_overrides(self, overrides: dict[str, Any]) -> Settings:
        unsafe = set(overrides) - SAFE_RELOAD_FIELDS
        if unsafe:
            raise SettingsError(
                "These settings require a restart and cannot change at runtime: "
                + ", ".join(sorted(unsafe))
            )
        try:
            self._settings = self._settings.model_copy(update=overrides)
        except ValidationError as exc:
            raise SettingsError(_format_validation(exc)) from exc
        return self._settings


_manager: SettingsManager | None = None


def get_settings_manager() -> SettingsManager:
    global _manager
    if _manager is None:
        _manager = SettingsManager()
    return _manager


def get_settings() -> Settings:
    return get_settings_manager().settings


def reset_settings_manager(manager: SettingsManager | None = None) -> None:
    global _manager
    _manager = manager


def load_settings_for_tests(
    *,
    env: dict[str, str] | None = None,
    user_file: Path | None = None,
    env_file: Path | None = None,
) -> Settings:
    saved = {k: os.environ.get(k) for k in (env or {})}
    try:
        if env:
            os.environ.update(env)
        return _build_settings(env_file=env_file, user_file=user_file)
    finally:
        for key, old in saved.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old
