from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class TaskCreate(BaseModel):
    title: str
    description: str = ""
    status: str = "open"
    project_key: str | None = None


class TaskUpdate(BaseModel):
    expected_version: int
    title: str | None = None
    description: str | None = None
    status: str | None = None


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    description: str
    status: str
    project_key: str | None
    version: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None


class TaskSearchResult(BaseModel):
    items: list[TaskRead] = Field(default_factory=list)
