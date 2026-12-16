from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Job
from app.services.jobs import JobService

Handler = Callable[[AsyncSession, Job], Awaitable[dict[str, Any]]]


async def handle_echo(session: AsyncSession, job: Job) -> dict[str, Any]:
    svc = JobService(session)
    message = str(job.payload.get("message") or "pong")
    await svc.set_progress(job.id, {"pct": 50, "stage": "echo"})
    if job.cancel_requested:
        raise RuntimeError("cancelled")
    await svc.set_progress(job.id, {"pct": 100, "stage": "done"})
    return {"echo": message}


async def handle_sleep(session: AsyncSession, job: Job) -> dict[str, Any]:
    svc = JobService(session)
    seconds = float(job.payload.get("seconds") or 0.2)
    steps = max(1, int(job.payload.get("steps") or 4))
    for i in range(steps):
        await session.refresh(job)
        if job.cancel_requested:
            raise RuntimeError("cancelled")
        await svc.set_progress(
            job.id, {"pct": int((i + 1) / steps * 100), "stage": f"sleep_{i+1}"}
        )
        await asyncio.sleep(seconds / steps)
    return {"slept": seconds}


async def handle_reminder(session: AsyncSession, job: Job) -> dict[str, Any]:
    text = str(job.payload.get("text") or "reminder")
    return {"reminded": text, "at": job.payload.get("at")}


async def handle_daily_briefing(session: AsyncSession, job: Job) -> dict[str, Any]:
    return {
        "briefing": "Daily briefing placeholder",
        "items": job.payload.get("items") or [],
    }


async def handle_import_upload(session: AsyncSession, job: Job) -> dict[str, Any]:
    svc = JobService(session)
    path = str(job.payload.get("path") or "")
    await svc.set_progress(job.id, {"pct": 10, "stage": "validate", "path": path})
    await asyncio.sleep(0.05)
    await session.refresh(job)
    if job.cancel_requested:
        raise RuntimeError("cancelled")
    await svc.set_progress(job.id, {"pct": 100, "stage": "imported", "path": path})
    return {"imported": path, "bytes": job.payload.get("bytes")}


async def handle_stream_demo(session: AsyncSession, job: Job) -> dict[str, Any]:
    # Stream demo is primarily API-side; job just marks completion
    return {"ok": True}


HANDLERS: dict[str, Handler] = {
    "echo": handle_echo,
    "sleep": handle_sleep,
    "reminder": handle_reminder,
    "daily_briefing": handle_daily_briefing,
    "import_upload": handle_import_upload,
    "stream_demo": handle_stream_demo,
}


async def dispatch(session: AsyncSession, job: Job) -> dict[str, Any]:
    handler = HANDLERS.get(job.kind)
    if handler is None:
        raise ValueError(f"Unknown job kind: {job.kind}")
    return await handler(session, job)
