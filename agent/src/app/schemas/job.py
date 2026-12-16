from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class JobCreate(BaseModel):
    kind: str
    payload: dict[str, Any] = Field(default_factory=dict)
    priority: int = 100
    run_after: datetime | None = None
    missed_policy: str | None = None


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    status: str
    priority: int
    payload: dict[str, Any]
    result: dict[str, Any] | None
    error: str | None
    attempts: int
    max_attempts: int
    run_after: datetime
    missed_policy: str
    cancel_requested: bool
    progress_json: dict[str, Any] | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ScheduleCreate(BaseModel):
    kind: str
    payload: dict[str, Any] = Field(default_factory=dict)
    timezone: str = "Asia/Kolkata"
    rrule: str | None = None
    next_run_at: datetime
    missed_policy: str = "run_late"


class ScheduleRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    payload: dict[str, Any]
    timezone: str
    rrule: str | None
    next_run_at: datetime
    enabled: bool
    missed_policy: str
    last_enqueued_job_id: str | None
    created_at: datetime


class UploadCreate(BaseModel):
    filename: str
    total_bytes: int
    content_type: str = "application/octet-stream"


class UploadRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    filename: str
    content_type: str
    total_bytes: int
    received_bytes: int
    chunk_size: int
    status: str
    import_job_id: str | None
    created_at: datetime
