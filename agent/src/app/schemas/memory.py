from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class MemoryCreate(BaseModel):
    key: str
    value: str
    source: str = "user"
    confidence: float = 1.0


class MemoryUpdate(BaseModel):
    expected_version: int
    value: str | None = None
    source: str | None = None
    confidence: float | None = None


class MemoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    key: str
    value: str
    source: str
    confidence: float
    version: int
    created_at: datetime
    updated_at: datetime
