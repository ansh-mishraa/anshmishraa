from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class IndexRequest(BaseModel):
    path: str = Field(min_length=1, max_length=1500)
    mode: Literal["index", "repair", "rebuild"] = "index"
    force: bool = False


class IndexResponse(BaseModel):
    job_id: str
    root: str
    mode: str


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    rel_path: str
    title: str
    kind: str
    status: str
    error: str | None
    chunk_count: int
    sensitivity: str
    group_name: str | None
    project: str | None
    category: str | None
    family_key: str
    indexed_at: datetime | None


class IndexStateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    root: str
    status: str
    files_total: int
    files_done: int
    files_failed: int
    last_path: str | None
    last_job_id: str | None
    last_error: str | None
    embedder: str
    updated_at: datetime


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int | None = Field(default=None, ge=1, le=50)
    max_sensitivity: Literal["Public", "Internal", "Confidential", "Restricted"] | None = None


class QualityRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    created_at: datetime
    embedder: str
    total: int
    passed: int
    score: float
    details: dict[str, Any]
