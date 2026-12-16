"""M7 tables: durable agent runs, meetings + commitments, long-term memory facts."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models.mixins import TimestampMixin, new_id


class AgentRun(Base, TimestampMixin):
    """One execution of a LangGraph assistant. `thread_id` ties it to its checkpoints."""

    __tablename__ = "agent_runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    # queued | running | succeeded | partial | interrupted | failed
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued", index=True)
    thread_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    origin: Mapped[str] = mapped_column(String(16), nullable=False, default="start")  # start|replay|branch
    parent_run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    fork_checkpoint_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    head_checkpoint_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    input: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)  # temporary|permanent
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)


class AgentRunEvent(Base):
    """Progress feed rows. Written by whichever process runs the graph; read by the SSE endpoint."""

    __tablename__ = "agent_run_events"
    __table_args__ = (Index("ix_agent_run_events_run_seq", "run_id", "seq"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(String(32), ForeignKey("agent_runs.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    event: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class AgentCheckpoint(Base):
    """LangGraph checkpoint state for one thread (see agents/checkpoint.py)."""

    __tablename__ = "agent_checkpoints"

    thread_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Meeting(Base, TimestampMixin):
    __tablename__ = "meetings"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    transcript_sha: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    series_key: Mapped[str] = mapped_column(String(200), nullable=False, default="", index=True)
    held_on: Mapped[str | None] = mapped_column(String(10), nullable=True)  # ISO date
    source: Mapped[str | None] = mapped_column(String(300), nullable=True)
    participants: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    decisions: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    topics: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    transcript: Mapped[str] = mapped_column(Text, nullable=False, default="")
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True)


class Commitment(Base, TimestampMixin):
    """A promise made in a meeting, followed across later meetings until closed."""

    __tablename__ = "commitments"
    __table_args__ = (UniqueConstraint("fingerprint", name="uq_commitments_fingerprint"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    meeting_id: Mapped[str] = mapped_column(String(32), ForeignKey("meetings.id", ondelete="CASCADE"))
    owner: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    text: Mapped[str] = mapped_column(Text, nullable=False)
    due: Mapped[str | None] = mapped_column(String(10), nullable=True)  # ISO date or null (vague)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open", index=True)
    quote: Mapped[str] = mapped_column(Text, nullable=False, default="")
    speaker: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    task_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    mentions: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    closed_meeting_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    history: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)


class MemoryFact(Base, TimestampMixin):
    """One thing the assistant believes about the user, with where it came from."""

    __tablename__ = "memory_facts"
    __table_args__ = (Index("ix_memory_facts_key_status", "key", "status"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    key: Mapped[str] = mapped_column(String(120), nullable=False)  # the "slot", e.g. preferred_language
    value: Mapped[str] = mapped_column(Text, nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    # active | conflict | superseded | expired
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.6)
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    superseded_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    flags: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    sources: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    history: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)


class MemoryBlock(Base):
    """'Never remember this': a fingerprint of a forgotten fact so it is not learned again."""

    __tablename__ = "memory_blocks"

    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
