"""Assistant tests: fake provider, real Postgres. Skipped automatically if the DB is down."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.assistants.kinds import (
    CalendarAssistant,
    ChatbotAssistant,
    PersonalisedAssistant,
    TaskAssistant,
)
from app.db.base import Base
from tests._db import create_schema
from app.db.models import MemoryItem
from app.llm.gateway import LLMGateway
from app.llm.ledger import InMemoryLedger
from app.llm.providers import FakeProvider
from app.llm.registry import ModelRegistry
from app.llm.types import ProviderResponse
from app.settings import get_settings


@pytest.fixture
async def session():
    engine = create_async_engine(get_settings().database_url)
    try:
        async with engine.begin() as conn:
            await create_schema(conn)
    except OSError:
        await engine.dispose()
        pytest.skip("Postgres not available")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        yield s
        await s.rollback()
    await engine.dispose()


def _gw(*replies: str) -> tuple[LLMGateway, FakeProvider, InMemoryLedger]:
    provider = FakeProvider([ProviderResponse(r, 10, 10) for r in replies])
    ledger = InMemoryLedger()
    gw = LLMGateway(provider=provider, registry=ModelRegistry(), ledger=ledger)
    return gw, provider, ledger


async def test_chatbot_persists_conversation(session: AsyncSession) -> None:
    gw, provider, _ = _gw("Hello!", "Still here.")
    bot = ChatbotAssistant(session, gw)
    first = await bot.chat("hi")
    second = await bot.chat("again", conversation_id=first.conversation_id)
    assert second.conversation_id == first.conversation_id
    # second call must have seen the first exchange as history
    sent = [m.content for m in provider.calls[1][1]]
    assert "hi" in sent and "Hello!" in sent


async def test_personalised_uses_profile(session: AsyncSession) -> None:
    profile = {
        "display_name": "Meera",
        "organization": "Lumora Systems",
        "timezone": "Asia/Kolkata",
        "communication_style": {"tone": "friendly-professional", "verbosity": "concise"},
    }
    await session.execute(text("DELETE FROM memory_items WHERE key = 'profile'"))
    session.add(MemoryItem(key="profile", value=json.dumps(profile), source="test"))
    await session.flush()

    gw, provider, _ = _gw("ok")
    await PersonalisedAssistant(session, gw).chat("plan my day")
    system = provider.calls[0][1][0].content
    assert "Meera" in system and "Asia/Kolkata" in system and "concise" in system


async def test_task_assistant_goes_through_task_service(session: AsyncSession) -> None:
    gw, _, _ = _gw(
        'Adding it.\nACTION {"tool": "create_task", "args": {"title": "Call Priya", "project_key": "Alpha"}}'
    )
    reply = await TaskAssistant(session, gw).chat("remind me to call Priya")
    assert reply.tool_calls and reply.tool_calls[0]["tool"] == "create_task"
    assert "Created task 'Call Priya'" in reply.text


async def test_calendar_assistant_creates_event(session: AsyncSession) -> None:
    gw, _, _ = _gw(
        'ACTION {"tool": "create_event", "args": {"title": "Dentist", '
        '"starts_at": "2026-03-10T14:30:00+05:30", "ends_at": "2026-03-10T15:15:00+05:30"}}'
    )
    reply = await CalendarAssistant(session, gw).chat("book dentist 10 March 2:30pm")
    assert "Created event 'Dentist'" in reply.text


async def test_unknown_tool_is_refused(session: AsyncSession) -> None:
    gw, _, _ = _gw('ACTION {"tool": "delete_everything", "args": {}}')
    reply = await TaskAssistant(session, gw).chat("wipe it")
    assert "can't do 'delete_everything'" in reply.text
    assert reply.tool_calls == []
