from __future__ import annotations

import asyncio
import socket
import uuid

from app.db.session import reset_engine, session_scope
from app.jobs.handlers import dispatch
from app.logging_config import configure_logging
from app.observability import start_run
from app.services.jobs import JobService
from app.settings import get_settings


def _worker_id() -> str:
    return f"{socket.gethostname()}:{uuid.uuid4().hex[:8]}"


async def process_one(worker_id: str, limiter: asyncio.Semaphore) -> bool:
    async with limiter:
        async with session_scope() as session:
            svc = JobService(session)
            await svc.enqueue_due_schedules()
            job = await svc.claim_next(worker_id)
            if job is None:
                return False
            job_id = job.id
            try:
                result = await dispatch(session, job)
                await session.refresh(job)
                if job.cancel_requested:
                    await svc.fail(job_id, "cancelled")
                else:
                    await svc.succeed(job_id, result)
            except Exception as exc:  # noqa: BLE001 — job boundary
                await svc.fail(job_id, str(exc))
            return True


async def run_worker(*, once: bool = False) -> None:
    settings = get_settings()
    configure_logging(settings)
    start_run(settings)
    reset_engine()
    worker_id = _worker_id()

    while True:
        settings = get_settings()
        limiter = asyncio.Semaphore(max(1, settings.max_concurrent_jobs))
        poll_s = max(50, settings.job_poll_interval_ms) / 1000.0
        worked = await process_one(worker_id, limiter)
        if once:
            return
        if not worked:
            await asyncio.sleep(poll_s)


def main() -> None:
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
