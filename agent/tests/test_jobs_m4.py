from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.base import Base
from app.db.session import reset_engine
from app.jobs.policies import apply_missed_policy, backoff_seconds, resolve_missed_policy
from app.main import create_app
from app.services.cache import TtlCache, reset_cache
from app.services.jobs import JobService
from app.services.progress import reset_progress_bus
from app.settings import get_settings
from app.worker import process_one
import asyncio


@pytest.fixture
async def db_session():
    settings = get_settings()
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(
            __import__("sqlalchemy").text(
                "TRUNCATE job_attempts, jobs, scheduled_jobs, upload_sessions CASCADE"
            )
        )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
        await session.rollback()
    await engine.dispose()
    reset_engine()


def test_missed_policies() -> None:
    now = datetime(2026, 3, 2, 10, 0, tzinfo=timezone.utc)
    late = now - timedelta(hours=2)
    assert apply_missed_policy(policy="run_late", scheduled_for=late, now=now) == "enqueue"
    assert apply_missed_policy(policy="drop", scheduled_for=late, now=now) == "drop"
    assert (
        apply_missed_policy(
            policy="merge",
            scheduled_for=late,
            now=now,
            merge_window=timedelta(hours=1),
        )
        == "drop"
    )
    assert (
        apply_missed_policy(
            policy="merge",
            scheduled_for=now - timedelta(minutes=10),
            now=now,
            merge_window=timedelta(hours=1),
        )
        == "enqueue"
    )
    assert resolve_missed_policy("daily_briefing") == "merge"
    assert backoff_seconds(1) == 2
    assert backoff_seconds(10) == 60


def test_ttl_cache_invalidate() -> None:
    reset_cache()
    c = TtlCache(default_ttl=60)
    c.set("notes:search:a", [{"id": "1"}])
    assert c.get("notes:search:a") is not None
    c.invalidate("notes:")
    assert c.get("notes:search:a") is None


@pytest.mark.asyncio
async def test_enqueue_claim_succeed(db_session: AsyncSession) -> None:
    svc = JobService(db_session)
    job = await svc.enqueue(kind="echo", payload={"message": "hi"})
    await db_session.commit()

    claimed = await svc.claim_next("test-worker")
    assert claimed is not None
    assert claimed.id == job.id
    assert claimed.status == "running"
    done = await svc.succeed(claimed.id, {"echo": "hi"})
    assert done.status == "succeeded"


@pytest.mark.asyncio
async def test_worker_processes_echo(db_session: AsyncSession) -> None:
    from sqlalchemy import select

    from app.db.models import Job

    svc = JobService(db_session)
    job = await svc.enqueue(kind="echo", payload={"message": "worker"})
    await db_session.commit()

    limiter = asyncio.Semaphore(2)
    assert await process_one("w1", limiter) is True

    db_session.expire_all()  # sync method, not awaitable
    refreshed = await db_session.scalar(select(Job).where(Job.id == job.id))
    assert refreshed is not None
    assert refreshed.status == "succeeded"
    assert refreshed.result == {"echo": "worker"}


@pytest.mark.asyncio
async def test_jobs_api_and_stream() -> None:
    reset_progress_bus()
    reset_cache()
    reset_engine()
    settings = get_settings()
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()

    app = create_app()
    headers = {"Authorization": "Bearer test-api-token"}
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(
            "/v1/jobs",
            headers=headers,
            json={"kind": "echo", "payload": {"message": "api"}},
        )
        assert r.status_code == 200, r.text
        job_id = r.json()["id"]

        # process via worker
        limiter = asyncio.Semaphore(1)
        assert await process_one("api-w", limiter) is True

        g = await client.get(f"/v1/jobs/{job_id}", headers=headers)
        assert g.status_code == 200
        assert g.json()["status"] == "succeeded"

        # SSE demo (read a few chunks)
        async with client.stream("GET", "/v1/stream/demo", headers=headers) as resp:
            assert resp.status_code == 200
            chunks = []
            async for line in resp.aiter_lines():
                if line:
                    chunks.append(line)
                if len(chunks) >= 4:
                    break
            assert any("token" in c or "event:" in c for c in chunks)
