from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class RunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    status: str  # queued | running | succeeded | partial | interrupted | failed
    origin: str  # start | replay | branch
    parent_run_id: str | None = None
    fork_checkpoint_id: str | None = None
    head_checkpoint_id: str | None = None
    attempts: int = 0
    cost_usd: float = 0.0
    input: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] | None = None
    error: str | None = None
    error_kind: str | None = None  # temporary | permanent
    cancel_requested: bool = False
    job_id: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    reused: bool = False  # true when the same job was already done and this is its saved run


class RunCreate(BaseModel):
    kind: str
    input: dict[str, Any] = Field(default_factory=dict)
    wait: bool = True  # false: queue it for the worker and return at once
    force: bool = False  # run again even if the same job already has a run


class RunEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    seq: int
    event: str
    payload: dict[str, Any]
    created_at: datetime | None = None


class ReplayRequest(BaseModel):
    checkpoint_id: str
    wait: bool = True


class BranchRequest(ReplayRequest):
    patch: dict[str, Any] = Field(default_factory=dict)


class MeetingAnalyze(BaseModel):
    transcript: str | None = None
    source: str | None = Field(default=None, description="Seed transcript file name, e.g. mt04-beacon-weekly-sync-2026-03-06.txt")
    title: str | None = None
    held_on: str | None = None
    wait: bool = True
    force: bool = False


class PresentationCreate(BaseModel):
    topic: str | None = None
    source_text: str | None = None
    source_path: str | None = None
    audience: str | None = None
    template: str = "corporate"
    slide_count: int = Field(default=6, ge=1, le=20)
    chart_data: dict[str, float] = Field(default_factory=dict)
    wait: bool = True


class EmailAssist(BaseModel):
    message: str | None = None
    source: str | None = Field(default=None, description="Seed mail thread file name (used when message is empty)")
    instructions: str | None = None
    tone: str = "professional"
    wait: bool = True


class MemoryCreate(BaseModel):
    key: str
    value: str
    statement: str | None = None
    pinned: bool = False
    ttl_days: int | None = Field(default=None, ge=1, le=3650)


class MemoryCorrect(BaseModel):
    value: str
    statement: str | None = None


class MemoryLearn(BaseModel):
    text: str = Field(min_length=3, max_length=4000)
    explicit: bool = False
