from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class CalendarEventCreate(BaseModel):
    title: str
    description: str = ""
    starts_at: datetime
    ends_at: datetime
    timezone: str = "Asia/Kolkata"
    rrule: str | None = None
    exdates_json: dict | None = None


class CalendarEventUpdate(BaseModel):
    expected_version: int
    title: str | None = None
    description: str | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    timezone: str | None = None
    rrule: str | None = None
    exdates_json: dict | None = None


class CalendarEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    description: str
    starts_at: datetime
    ends_at: datetime
    timezone: str
    rrule: str | None
    exdates_json: dict | None
    version: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None
