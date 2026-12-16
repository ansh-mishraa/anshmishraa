"""One safe way to change a versioned row: compare-and-set on `version`, then reload."""

from __future__ import annotations

from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import ConflictError


async def versioned_update(
    session: AsyncSession,
    model: Any,
    obj: Any,
    values: dict[str, Any],
    *,
    expected_version: int | None = None,
    label: str = "Record",
) -> Any:
    """UPDATE ... WHERE id AND version = expected; bumps version; reloads `obj`.

    Raises ConflictError if someone else changed the row first (optimistic concurrency).
    """
    expected = obj.version if expected_version is None else expected_version
    result = await session.execute(
        update(model)
        .where(model.id == obj.id, model.version == expected)
        .values(**values, version=expected + 1)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount == 0:
        raise ConflictError(f"{label} {obj.id} version conflict (expected {expected})")
    await session.refresh(obj)
    return obj
