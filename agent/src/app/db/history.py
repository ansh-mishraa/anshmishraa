from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.change_history import ChangeHistory


async def append_history(
    session: AsyncSession,
    *,
    entity_type: str,
    entity_id: str,
    version: int,
    snapshot: dict[str, Any],
    reason: str = "update",
) -> ChangeHistory:
    row = ChangeHistory(
        entity_type=entity_type,
        entity_id=entity_id,
        version=version,
        snapshot=snapshot,
        reason=reason,
    )
    session.add(row)
    await session.flush()
    return row


async def list_history(
    session: AsyncSession, entity_type: str, entity_id: str
) -> list[ChangeHistory]:
    result = await session.scalars(
        select(ChangeHistory)
        .where(
            ChangeHistory.entity_type == entity_type,
            ChangeHistory.entity_id == entity_id,
        )
        .order_by(ChangeHistory.version.asc())
    )
    return list(result)
