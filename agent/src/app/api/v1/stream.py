from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_token
from app.services.jobs import JobService
from app.services.progress import get_progress_bus

router = APIRouter(tags=["stream"], dependencies=[Depends(require_token)])


@router.get("/stream/demo")
async def stream_demo(request: Request, db: AsyncSession = Depends(get_db)) -> StreamingResponse:
    """SSE token demo with cancel on client disconnect."""
    job = await JobService(db).enqueue(kind="stream_demo", payload={"source": "sse"})
    await db.commit()

    async def event_gen():
        from app.db.session import session_scope

        bus = get_progress_bus()
        q = await bus.subscribe(f"job:{job.id}")
        try:
            tokens = ["Hello", " from", " M4", " streaming", "."]
            for i, tok in enumerate(tokens):
                if await request.is_disconnected():
                    async with session_scope() as session:
                        await JobService(session).cancel(job.id)
                    yield f"event: cancelled\ndata: {json.dumps({'job_id': job.id})}\n\n"
                    return
                payload = {"token": tok, "i": i, "job_id": job.id}
                yield f"event: token\ndata: {json.dumps(payload)}\n\n"
                await bus.publish(f"job:{job.id}", "token", payload)
                await asyncio.sleep(0.05)
            yield f"event: done\ndata: {json.dumps({'job_id': job.id})}\n\n"
        finally:
            await bus.unsubscribe(f"job:{job.id}", q)

    return StreamingResponse(event_gen(), media_type="text/event-stream")


@router.get("/progress")
async def progress_feed(
    request: Request,
    topic: str = "*",
) -> StreamingResponse:
    """Multiplex progress SSE for job:* topics (or *)."""

    async def event_gen():
        bus = get_progress_bus()
        q = await bus.subscribe(topic)
        try:
            yield f"event: ready\ndata: {json.dumps({'topic': topic})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield "event: ping\ndata: {}\n\n"
                    continue
                if msg is None:
                    break
                yield f"event: {msg.event}\ndata: {json.dumps(msg.to_dict())}\n\n"
        finally:
            await bus.unsubscribe(topic, q)

    return StreamingResponse(event_gen(), media_type="text/event-stream")
