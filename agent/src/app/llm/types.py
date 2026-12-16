from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from app.errors import AppError

Role = Literal["system", "user", "assistant"]


@dataclass(frozen=True)
class ChatMessage:
    role: Role
    content: str


@dataclass
class ProviderResponse:
    text: str
    input_tokens: int
    output_tokens: int


@dataclass
class LLMResult:
    text: str
    model_id: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    fallbacks_used: list[str] = field(default_factory=list)
    attempts: int = 1


class ProviderError(AppError):
    """Provider failure with a coarse `kind` used by fallback rules."""

    def __init__(self, message: str, *, kind: str = "server_error") -> None:
        super().__init__(message)
        self.kind = kind


class ModelBlockedError(AppError):
    pass


@dataclass
class AttemptRecord:
    model_id: str
    attempt: int
    error_kind: str
    message: str


class FallbackExhaustedError(AppError):
    """Every model/retry option failed. Carries what was tried."""

    def __init__(self, tried: list[AttemptRecord]) -> None:
        self.tried = tried
        summary = "; ".join(f"{t.model_id}#{t.attempt}:{t.error_kind}" for t in tried)
        super().__init__(f"All LLM options exhausted: {summary}")
