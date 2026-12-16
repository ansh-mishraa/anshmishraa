from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ConversationCreate(BaseModel):
    title: str = ""


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    version: int
    created_at: datetime
    updated_at: datetime


class MessageCreate(BaseModel):
    conversation_id: str
    role: str
    content: str = ""


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    conversation_id: str
    role: str
    content: str
    version: int
    created_at: datetime
    updated_at: datetime


class MessageSearchResult(BaseModel):
    items: list[MessageRead] = Field(default_factory=list)
