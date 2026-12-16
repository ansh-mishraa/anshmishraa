from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import LlmUsage


@dataclass
class UsageEntry:
    run_id: str
    purpose: str
    model_id: str
    requested_model: str
    input_text: str
    output_text: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    success: bool
    error_kind: str | None = None
    fallbacks: list[str] = field(default_factory=list)
    attempts: int = 1


class Ledger(Protocol):
    async def record(self, entry: UsageEntry) -> None: ...

    async def total_cost(self) -> float: ...


class InMemoryLedger:
    def __init__(self) -> None:
        self.entries: list[UsageEntry] = []

    async def record(self, entry: UsageEntry) -> None:
        self.entries.append(entry)

    async def total_cost(self) -> float:
        return round(sum(e.cost_usd for e in self.entries), 8)


class DbLedger:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def record(self, entry: UsageEntry) -> None:
        self.session.add(
            LlmUsage(
                run_id=entry.run_id,
                purpose=entry.purpose,
                model_id=entry.model_id,
                requested_model=entry.requested_model,
                input_text=entry.input_text,
                output_text=entry.output_text,
                input_tokens=entry.input_tokens,
                output_tokens=entry.output_tokens,
                cost_usd=entry.cost_usd,
                success=entry.success,
                error_kind=entry.error_kind,
                fallbacks_json=entry.fallbacks or None,
                attempts=entry.attempts,
            )
        )
        await self.session.flush()

    async def total_cost(self) -> float:
        value = await self.session.scalar(select(func.coalesce(func.sum(LlmUsage.cost_usd), 0.0)))
        return round(float(value or 0.0), 8)

    async def recent(self, limit: int = 50) -> list[LlmUsage]:
        rows = await self.session.scalars(
            select(LlmUsage).order_by(LlmUsage.created_at.desc()).limit(limit)
        )
        return list(rows)
