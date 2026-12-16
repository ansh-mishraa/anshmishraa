from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Job, JobAttempt, ScheduledJob
from app.errors import NotFoundError
from app.jobs.policies import apply_missed_policy, backoff_seconds, resolve_missed_policy
from app.observability import get_observability
from app.services.progress import get_progress_bus
from app.settings import get_settings


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class JobService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def enqueue(
        self,
        *,
        kind: str,
        payload: dict[str, Any] | None = None,
        priority: int = 100,
        run_after: datetime | None = None,
        missed_policy: str | None = None,
        max_attempts: int | None = None,
    ) -> Job:
        settings = get_settings()
        policy = resolve_missed_policy(kind, missed_policy)
        job = Job(
            kind=kind,
            status="queued",
            priority=priority,
            payload=payload or {},
            run_after=run_after or _utcnow(),
            missed_policy=policy,
            max_attempts=max_attempts or settings.job_max_attempts,
        )
        self.session.add(job)
        await self.session.flush()
        get_observability().record("job.enqueued", measures={"job_id": job.id, "kind": kind})
        await get_progress_bus().publish(f"job:{job.id}", "enqueued", {"kind": kind})
        return job

    async def get(self, job_id: str) -> Job:
        job = await self.session.get(Job, job_id)
        if job is None:
            raise NotFoundError(f"Job not found: {job_id}")
        return job

    async def cancel(self, job_id: str) -> Job:
        job = await self.get(job_id)
        if job.status in {"succeeded", "dead", "cancelled"}:
            return job
        job.cancel_requested = True
        if job.status == "queued":
            job.status = "cancelled"
            job.finished_at = _utcnow()
        await self.session.flush()
        get_observability().record("job.cancel_requested", measures={"job_id": job.id})
        await get_progress_bus().publish(f"job:{job.id}", "cancel_requested", {})
        return job

    async def reclaim_stale(self, now: datetime | None = None) -> int:
        """Requeue (or kill) 'running' jobs whose worker stopped heartbeating (crashed/killed).

        A live worker refreshes `locked_at` on every progress update, so only abandoned
        jobs are older than `job_lock_timeout_s`. Returns how many jobs were touched.
        """
        now = now or _utcnow()
        cutoff = now - timedelta(seconds=get_settings().job_lock_timeout_s)
        rows = (
            await self.session.execute(
                select(Job).where(Job.status == "running", Job.locked_at < cutoff).with_for_update(skip_locked=True)
            )
        ).scalars().all()
        for job in rows:
            attempt = await self.session.scalar(
                select(JobAttempt).where(JobAttempt.job_id == job.id, JobAttempt.attempt_no == job.attempts)
            )
            if attempt is not None and attempt.status == "running":
                attempt.status = "abandoned"
                attempt.error = "worker lock expired"
                attempt.finished_at = now
            job.locked_by = None
            if job.attempts >= job.max_attempts:
                job.status = "dead"
                job.error = "worker lock expired"
                job.finished_at = now
            else:
                job.status = "queued"
                job.run_after = now
            get_observability().record(
                "job.reclaimed", status="error", measures={"job_id": job.id, "kind": job.kind, "to": job.status}
            )
        if rows:
            await self.session.flush()
        return len(rows)

    async def claim_next(self, worker_id: str) -> Job | None:
        """Claim one due queued job with SKIP LOCKED."""
        now = _utcnow()
        await self.reclaim_stale(now)
        result = await self.session.execute(
            text(
                """
                SELECT id FROM jobs
                WHERE status = 'queued'
                  AND run_after <= :now
                  AND cancel_requested = false
                ORDER BY priority ASC, run_after ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
                """
            ),
            {"now": now},
        )
        row = result.first()
        if row is None:
            return None
        job_id = row[0]
        job = await self.get(job_id)
        job.status = "running"
        job.locked_by = worker_id
        job.locked_at = now
        job.started_at = now
        job.attempts += 1
        attempt = JobAttempt(
            job_id=job.id,
            attempt_no=job.attempts,
            status="running",
            worker_id=worker_id,
            started_at=now,
        )
        self.session.add(attempt)
        await self.session.flush()
        get_observability().record(
            "job.started",
            measures={"job_id": job.id, "kind": job.kind, "attempt": job.attempts},
        )
        await get_progress_bus().publish(
            f"job:{job.id}", "started", {"attempt": job.attempts, "worker_id": worker_id}
        )
        return job

    async def set_progress(self, job_id: str, progress: dict[str, Any]) -> None:
        job = await self.get(job_id)
        job.progress_json = progress
        job.locked_at = _utcnow()  # heartbeat: proves the worker is alive
        await self.session.flush()
        await get_progress_bus().publish(f"job:{job_id}", "progress", progress)

    async def succeed(self, job_id: str, result: dict[str, Any] | None = None) -> Job:
        job = await self.get(job_id)
        now = _utcnow()
        job.status = "succeeded"
        job.result = result or {}
        job.finished_at = now
        job.locked_by = None
        await self._finish_attempt(job, "succeeded")
        await self.session.flush()
        get_observability().record(
            "job.succeeded", measures={"job_id": job.id, "kind": job.kind}
        )
        await get_progress_bus().publish(f"job:{job.id}", "succeeded", result or {})
        return job

    async def fail(self, job_id: str, error: str) -> Job:
        job = await self.get(job_id)
        now = _utcnow()
        await self._finish_attempt(job, "failed", error=error)
        if job.cancel_requested:
            job.status = "cancelled"
            job.error = error
            job.finished_at = now
            job.locked_by = None
            await self.session.flush()
            await get_progress_bus().publish(f"job:{job.id}", "cancelled", {"error": error})
            return job

        if job.attempts >= job.max_attempts:
            job.status = "dead"
            job.error = error
            job.finished_at = now
            job.locked_by = None
            await self.session.flush()
            get_observability().record(
                "job.dead",
                status="error",
                measures={"job_id": job.id, "kind": job.kind, "error": error},
            )
            await get_progress_bus().publish(f"job:{job.id}", "dead", {"error": error})
            return job

        delay = backoff_seconds(job.attempts)
        job.status = "queued"
        job.error = error
        job.run_after = now + timedelta(seconds=delay)
        job.locked_by = None
        await self.session.flush()
        get_observability().record(
            "job.retry",
            status="error",
            measures={
                "job_id": job.id,
                "kind": job.kind,
                "delay_s": delay,
                "error": error,
            },
        )
        await get_progress_bus().publish(
            f"job:{job.id}", "retry", {"delay_s": delay, "error": error}
        )
        return job

    async def _finish_attempt(
        self, job: Job, status: str, *, error: str | None = None
    ) -> None:
        result = await self.session.execute(
            select(JobAttempt)
            .where(JobAttempt.job_id == job.id, JobAttempt.attempt_no == job.attempts)
            .limit(1)
        )
        attempt = result.scalar_one_or_none()
        if attempt is None:
            return
        attempt.status = status
        attempt.error = error
        attempt.finished_at = _utcnow()

    async def enqueue_due_schedules(self) -> list[Job]:
        now = _utcnow()
        result = await self.session.scalars(
            select(ScheduledJob).where(
                ScheduledJob.enabled.is_(True),
                ScheduledJob.next_run_at <= now,
            )
        )
        created: list[Job] = []
        for sched in result:
            action = apply_missed_policy(
                policy=resolve_missed_policy(sched.kind, sched.missed_policy),
                scheduled_for=sched.next_run_at,
                now=now,
            )
            if action == "drop":
                get_observability().record(
                    "schedule.dropped",
                    measures={"schedule_id": sched.id, "kind": sched.kind},
                )
            else:
                job = await self.enqueue(
                    kind=sched.kind,
                    payload={**sched.payload, "schedule_id": sched.id},
                    missed_policy=sched.missed_policy,
                )
                sched.last_enqueued_job_id = job.id
                created.append(job)

            # advance next_run_at (simple: +1 day if daily RRULE-ish, else disable one-shot)
            if sched.rrule and "FREQ=DAILY" in sched.rrule.upper():
                sched.next_run_at = now + timedelta(days=1)
            elif sched.rrule:
                sched.next_run_at = now + timedelta(days=1)
            else:
                sched.enabled = False
        await self.session.flush()
        return created


async def list_jobs(
    session: AsyncSession, *, status: str | None = None, limit: int = 50
) -> list[Job]:
    stmt = select(Job).order_by(Job.created_at.desc()).limit(limit)
    if status:
        stmt = stmt.where(Job.status == status)
    result = await session.scalars(stmt)
    return list(result)
