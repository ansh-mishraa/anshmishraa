from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ModelRead(BaseModel):
    provider: str
    model_id: str
    enabled: bool
    input_per_mtok: float
    output_per_mtok: float
    tier: int
    is_default: bool = False
    is_fallback: bool = False


class DefaultModelUpdate(BaseModel):
    model_id: str


class DefaultModelResult(BaseModel):
    default_model: str
    warnings: list[str] = Field(default_factory=list)


class UsageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    run_id: str
    purpose: str
    model_id: str
    requested_model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    success: bool
    error_kind: str | None
    attempts: int
    created_at: datetime


class UsageSummary(BaseModel):
    total_cost_usd: float
    recent: list[UsageRead]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    conversation_id: str | None = None
    persona_id: str | None = None


class UnifiedChatRequest(ChatRequest):
    """POST /v1/chat. Leave `assistant` empty and the router decides."""

    assistant: str | None = None


class RouteRead(BaseModel):
    assistant: str
    method: str
    reason: str = ""


class AssistantInfo(BaseModel):
    kind: str
    description: str


class ChatResponse(BaseModel):
    conversation_id: str
    reply: str
    model_id: str
    cost_usd: float
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    sources: list[dict[str, Any]] = Field(default_factory=list)
    conflicts: list[dict[str, Any]] = Field(default_factory=list)
    run_id: str | None = None  # set when the reply came from a durable agent run (meetings, decks, email)
    route: RouteRead | None = None
