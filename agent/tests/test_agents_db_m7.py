"""M7 against real Postgres: durable checkpoints, run rows, meeting/memory stores, chat front doors.

Skipped automatically when Postgres is not reachable.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.agents.checkpoint import DbCheckpointStore
from app.agents.common import TemporaryAgentError
from app.agents.memory import MemoryService
from app.agents.stores import DbMemoryStore
from app.assistants.router import AssistantRouter
from app.db.models import AgentCheckpoint, AgentRun, AgentRunEvent, Commitment, Meeting, MemoryFact, Task
from app.db.session import get_session_factory, reset_engine
from app.services.runs import RunManager
from app.settings import get_settings, get_settings_manager
from tests._db import create_schema
from tests.m7_fakes import ScriptGateway, Seq
from tests.test_agents_m7 import COMMITMENTS_1, TRANSCRIPT_1, meeting_handlers


@pytest.fixture
async def factory():
    reset_engine()
    engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
    try:
        async with engine.begin() as conn:
            await create_schema(conn)
            await conn.execute(
                text(
                    "TRUNCATE agent_run_events, agent_runs, agent_checkpoints, commitments, meetings, "
                    "memory_facts, memory_blocks, tasks, messages, conversations CASCADE"
                )
            )
    except OSError:
        await engine.dispose()
        pytest.skip("Postgres not available")
    await engine.dispose()
    mgr = get_settings_manager()
    mgr._settings = mgr.settings.model_copy(update={"agent_retry_wait_ms": 0})
    yield get_session_factory()
    reset_engine()


async def count(factory, model) -> int:
    async with factory() as s:
        return int(await s.scalar(select(func.count()).select_from(model)) or 0)


async def test_run_survives_restart_using_postgres_checkpoints(factory):
    boom = TemporaryAgentError("rate limited")
    gw = ScriptGateway(meeting_handlers(**{"meeting.commitments": Seq([boom, boom, boom, COMMITMENTS_1])}))
    async with factory() as s:
        run, _ = await RunManager(s, gw).start("meeting", {"transcript": TRANSCRIPT_1})
        run_id = run.id
        assert run.status == "interrupted"
        await s.commit()
    assert await count(factory, AgentCheckpoint) == 1  # saved in Postgres, not in this process

    summaries = gw.calls["meeting.summary"]
    async with factory() as s:  # a "new process": new session, new manager, nothing shared in memory
        done = await RunManager(s, gw).resume(run_id)
        assert done.status == "succeeded", done.error
        await s.commit()
    assert gw.calls["meeting.summary"] == summaries
    assert await count(factory, Meeting) == 1 and await count(factory, Commitment) == 2 and await count(factory, Task) == 2
    assert await count(factory, AgentRunEvent) > 5


async def test_same_transcript_is_idempotent_in_the_database(factory):
    gw = ScriptGateway(meeting_handlers())
    async with factory() as s:
        first, _ = await RunManager(s, gw).start("meeting", {"transcript": TRANSCRIPT_1})
        await s.commit()
    async with factory() as s:
        again, reused = await RunManager(s, gw).start("meeting", {"transcript": TRANSCRIPT_1})
        assert reused and again.id == first.id
        forced, _ = await RunManager(s, gw).start("meeting", {"transcript": TRANSCRIPT_1}, force=True)
        await s.commit()
    assert await count(factory, AgentRun) == 2
    assert await count(factory, Meeting) == 1 and await count(factory, Commitment) == 2 and await count(factory, Task) == 2


async def test_replay_in_postgres_creates_a_new_thread(factory):
    gw = ScriptGateway(meeting_handlers())
    async with factory() as s:
        mgr = RunManager(s, gw)
        run, _ = await mgr.start("meeting", {"transcript": TRANSCRIPT_1})
        fan_out = next(h for h in await mgr.history(run.id) if "summarize" in h["next"])
        replay = await mgr.replay(run.id, fan_out["checkpoint_id"])
        await s.commit()
        assert replay.status == "succeeded" and replay.thread_id != run.thread_id
    assert await count(factory, AgentCheckpoint) == 2


async def test_memory_in_postgres(factory):
    async with factory() as s:
        svc = MemoryService(DbMemoryStore(s))
        a = await svc.remember("work_city", "Pune", confidence=0.7)
        b = await svc.remember("work_city", "Mumbai", confidence=0.75)
        assert b["outcome"] == "conflict"
        again = await svc.remember("work_city", "pune", confidence=0.6)
        assert again["outcome"] == "merged"
        await svc.forget(a["fact"]["id"])
        assert (await svc.remember("work_city", "Pune"))["outcome"] == "blocked"
    assert await count(factory, MemoryFact) == 1


async def test_chat_front_doors_and_memory_injection(factory):
    seen: list[str] = []

    def capture(messages):
        seen.append(messages[0].content)
        return "Sure."

    gw = ScriptGateway({**meeting_handlers(), "assistant.chatbot": capture, "router": '{"assistant": "meetings", "reason": "pasted transcript"}'})
    async with factory() as s:
        router = AssistantRouter(s, gw)
        reply, decision = await router.chat(TRANSCRIPT_1)  # one front door: a pasted transcript goes to the meeting agent
        assert decision.assistant == "meetings" and reply.run_id and "Commitments" in reply.text
        reply, decision = await router.chat(TRANSCRIPT_1, assistant="meetings")
        assert reply.run_id and "saved result" in reply.text and "Priya" in reply.text

        await MemoryService(DbMemoryStore(s)).remember("preferred_language", "Hindi", "Prefers replies in Hindi")
        await router.chat("please reply in Hindi", assistant="chatbot")
        assert any("Prefers replies in Hindi" in text for text in seen)

        gw.handlers["memory.extract"] = [{"key": "diet", "value": "vegetarian", "statement": "Is vegetarian", "confidence": 0.5}]
        reply, _ = await router.chat("remember that I am vegetarian", assistant="memory")
        assert "Remembered" in reply.text
        reply, _ = await router.chat("what do you remember about me", assistant="memory")
        assert "vegetarian" in reply.text and "Hindi" in reply.text
        reply, _ = await router.chat("forget that I am vegetarian", assistant="memory")
        assert "Forgot" in reply.text
        await s.commit()
