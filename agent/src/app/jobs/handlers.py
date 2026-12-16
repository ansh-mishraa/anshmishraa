from __future__ import annotations

import asyncio
import time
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


async def handle_index_folder(session: AsyncSession, job: Job) -> dict[str, Any]:
    """Index (or repair/rebuild) an allowlisted folder. Resumable: reruns skip unchanged files."""
    from app.db.session import get_session_factory
    from app.knowledge.indexer import KnowledgeIndexer

    svc = JobService(session)
    root = str(job.payload.get("root") or "")
    mode = str(job.payload.get("mode") or "index")
    force = bool(job.payload.get("force"))
    last_commit = 0.0

    async def on_progress(progress: dict[str, Any]) -> None:
        nonlocal last_commit
        await svc.set_progress(job.id, progress)
        now = time.monotonic()
        if now - last_commit >= 1.0:
            # Commit so progress is visible and the job row is not locked against cancel requests.
            await session.commit()
            last_commit = now

    async def should_cancel() -> bool:
        await session.refresh(job)
        return bool(job.cancel_requested)

    indexer = KnowledgeIndexer(get_session_factory())
    kwargs = {"job_id": job.id, "on_progress": on_progress, "should_cancel": should_cancel}
    if mode == "repair":
        report = await indexer.repair(root, **kwargs)
    elif mode == "rebuild":
        report = await indexer.rebuild(root, **kwargs)
    else:
        report = await indexer.index(root, force=force, **kwargs)
    if report.cancelled:
        raise RuntimeError("cancelled")
    return report.as_dict()


async def handle_agent_run(session: AsyncSession, job: Job) -> dict[str, Any]:
    """Run (or resume) a durable agent run in the worker.

    Temporary trouble raises, so the job queue retries it later with backoff and the run continues from
    its last saved step. A permanent failure is recorded on the run itself; the job did its work."""
    from app.agents.common import TEMPORARY, TemporaryAgentError
    from app.llm.gateway import LLMGateway
    from app.llm.ledger import DbLedger
    from app.services.runs import RunManager

    run_id = str(job.payload.get("run_id") or "")
    run = await RunManager(session, LLMGateway(ledger=DbLedger(session))).execute(run_id)
    if run.status == "interrupted" and run.error_kind == TEMPORARY:
        raise TemporaryAgentError(run.error or "temporary failure")
    return {"run_id": run.id, "status": run.status, "error": run.error}


HANDLERS: dict[str, Handler] = {
    "agent_run": handle_agent_run,
    "index_folder": handle_index_folder,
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
