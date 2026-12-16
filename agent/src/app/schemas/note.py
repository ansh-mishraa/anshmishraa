from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class NoteCreate(BaseModel):
    title: str = ""
    body: str = ""


class NoteUpdate(BaseModel):
    expected_version: int
    title: str | None = None
    body: str | None = None


class NoteRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    body: str
    version: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None


class NoteSearchResult(BaseModel):
    items: list[NoteRead] = Field(default_factory=list)
