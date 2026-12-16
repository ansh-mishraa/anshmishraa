from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Message, Note, Task


async def purge_expired(
    session: AsyncSession,
    *,
    retention_days_notes: int,
    retention_days_tasks: int,
    retention_days_messages: int,
) -> dict[str, int]:
    now = datetime.now(timezone.utc)
    notes_cut = now - timedelta(days=retention_days_notes)
    tasks_cut = now - timedelta(days=retention_days_tasks)
    messages_cut = now - timedelta(days=retention_days_messages)

    notes_deleted = await session.execute(delete(Note).where(Note.updated_at < notes_cut))
    tasks_deleted = await session.execute(delete(Task).where(Task.updated_at < tasks_cut))
    messages_deleted = await session.execute(
        delete(Message).where(Message.updated_at < messages_cut)
    )
    return {
        "notes": notes_deleted.rowcount or 0,
        "tasks": tasks_deleted.rowcount or 0,
        "messages": messages_deleted.rowcount or 0,
    }
