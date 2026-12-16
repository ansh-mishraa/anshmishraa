from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import engine_from_config, pool, text

load_dotenv()

from app.db.base import Base
from app.db.models import (  # noqa: F401 — register metadata for autogenerate
    CalendarEvent,
    ChangeHistory,
    Chunk,
    ChunkEmbedding,
    Conversation,
    Document,
    IndexState,
    QualityRun,
    Job,
    JobAttempt,
    LlmUsage,
    MemoryItem,
    Message,
    Note,
    ScheduledJob,
    Task,
    UploadSession,
    Workflow,
)

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

user = os.getenv("APP_DB_USER")
password = os.getenv("APP_DB_PASSWORD")
host = os.getenv("APP_DB_HOST", "127.0.0.1")
port = os.getenv("APP_DB_PORT", "5432")
database = os.getenv("APP_DB_NAME")

if not all([user, password, database]):
    raise RuntimeError("Set APP_DB_USER, APP_DB_PASSWORD, APP_DB_NAME in .env")

# Sync driver for Alembic (app runtime can still use asyncpg)
sync_url = f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{database}"
config.set_main_option("sqlalchemy.url", sync_url)

target_metadata = Base.metadata

# Must be non-empty or autogenerate writes `pass`
assert Base.metadata.tables, (
    "No tables on Base.metadata — model imports failed. "
    f"Imported: {[Note, Task, Message, Conversation, CalendarEvent, Workflow, MemoryItem, ChangeHistory]}"
)


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        # vector type must exist before any table that uses it (M6)
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        connection.commit()
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
