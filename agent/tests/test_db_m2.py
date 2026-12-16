from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.base import Base
from tests._db import create_schema
from app.db.models import Conversation  # noqa: F401 — registers metadata
from app.db.models import Message, Note, Task, Workflow, MemoryItem, CalendarEvent, ChangeHistory  # noqa: F401
from app.db.repositories import MessageRepository, NoteRepository, TaskRepository, purge_expired
from app.db.session import reset_engine
from app.errors import ConflictError
from app.settings import get_settings


async def _db_available(url: str) -> bool:
    engine = create_async_engine(url, pool_pre_ping=True)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def session():
    reset_engine()
    settings = get_settings()
    url = settings.database_url
    if not await _db_available(url):
        pytest.skip("Postgres not available — start docker compose db and set APP_DB_PASSWORD")

    engine = create_async_engine(url, pool_pre_ping=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await create_schema(conn)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as sess:
        yield sess
        await sess.rollback()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()
    reset_engine()


@pytest.mark.asyncio
async def test_note_create_search_history_restore(session: AsyncSession) -> None:
    notes = NoteRepository(session)
    note = await notes.create(title="Alpha plan", body="Beacon forecast for Helio")
    await session.commit()

    found = await notes.search("Beacon Helio")
    assert any(n.id == note.id for n in found)

    await notes.update(note.id, expected_version=1, body="Beacon forecast rewritten")
    await session.commit()

    history = await notes.history(note.id)
    assert len(history) >= 2

    restored = await notes.restore(note.id, to_version=1)
    await session.commit()
    assert "Helio" in restored.body or restored.version >= 3


@pytest.mark.asyncio
async def test_note_version_conflict(session: AsyncSession) -> None:
    notes = NoteRepository(session)
    note = await notes.create(title="Clash", body="v1")
    await session.commit()

    await notes.update(note.id, expected_version=1, body="v2")
    await session.commit()

    with pytest.raises(ConflictError):
        await notes.update(note.id, expected_version=1, body="stale")


@pytest.mark.asyncio
async def test_task_and_message_search(session: AsyncSession) -> None:
    tasks = TaskRepository(session)
    task = await tasks.create(title="Ship Alpha connector", description="risk review notes")
    await session.commit()
    assert any(t.id == task.id for t in await tasks.search("Alpha risk"))

    conversation = Conversation(title="c1")
    session.add(conversation)
    await session.flush()
    messages = MessageRepository(session)
    msg = await messages.create(
        conversation_id=conversation.id,
        role="user",
        content="What did Ahmed say about the budget",
    )
    await session.commit()
    assert any(m.id == msg.id for m in await messages.search("Ahmed budget"))


@pytest.mark.asyncio
async def test_conversation_cascade_deletes_messages(session: AsyncSession) -> None:
    conversation = Conversation(title="temp")
    session.add(conversation)
    await session.flush()
    messages = MessageRepository(session)
    await messages.create(conversation_id=conversation.id, role="user", content="bye")
    await session.commit()

    await session.delete(conversation)
    await session.commit()

    rows = await messages.search("bye")
    assert rows == []


@pytest.mark.asyncio
async def test_purge_expired_notes(session: AsyncSession) -> None:
    notes = NoteRepository(session)
    note = await notes.create(title="old", body="scrap")
    await session.commit()
    await session.execute(
        text("UPDATE notes SET updated_at = NOW() - INTERVAL '800 days' WHERE id = :id"),
        {"id": note.id},
    )
    await session.commit()

    deleted = await purge_expired(
        session,
        retention_days_notes=730,
        retention_days_tasks=365,
        retention_days_messages=730,
    )
    await session.commit()
    assert deleted["notes"] >= 1


@pytest.mark.asyncio
async def test_note_soft_delete_list_and_restore(session: AsyncSession) -> None:
    from app.errors import NotFoundError

    notes = NoteRepository(session)
    note = await notes.create(title="Plan", body="original body")
    await notes.update(note.id, expected_version=1, body="edited body")
    await session.commit()

    await notes.delete(note.id)
    await session.commit()

    # hidden from get / list / search, visible in the trash
    with pytest.raises(NotFoundError):
        await notes.get(note.id)
    assert all(n.id != note.id for n in await notes.list_notes())
    assert all(n.id != note.id for n in await notes.search("edited"))
    assert any(n.id == note.id for n in await notes.list_notes(deleted=True))
    with pytest.raises(NotFoundError):
        await notes.update(note.id, expected_version=3, body="nope")

    # history keeps unique, increasing versions: 1 create, 2 update, 3 delete
    assert [h.version for h in await notes.history(note.id)] == [1, 2, 3]

    # restoring an old version also brings the deleted note back
    restored = await notes.restore(note.id, to_version=1)
    await session.commit()
    assert restored.deleted_at is None
    assert restored.body == "original body"
    assert restored.version == 4
    assert any(n.id == note.id for n in await notes.list_notes())

    with pytest.raises(NotFoundError):
        await notes.restore(note.id, to_version=99)


@pytest.mark.asyncio
async def test_task_soft_delete_undelete_and_trash_purge(session: AsyncSession) -> None:
    tasks = TaskRepository(session)
    task = await tasks.create(title="Old chore", description="x")
    await session.commit()

    await tasks.delete(task.id)
    await session.commit()
    assert all(t.id != task.id for t in await tasks.list_tasks())

    undeleted = await tasks.undelete(task.id)
    await session.commit()
    assert undeleted.deleted_at is None

    await tasks.delete(task.id)
    await session.commit()
    await session.execute(
        text("UPDATE tasks SET deleted_at = NOW() - INTERVAL '40 days' WHERE id = :id"),
        {"id": task.id},
    )
    await session.commit()
    purged = await purge_expired(
        session,
        retention_days_notes=730,
        retention_days_tasks=365,
        retention_days_messages=730,
        retention_days_trash=30,
    )
    await session.commit()
    assert purged["trash"] >= 1
