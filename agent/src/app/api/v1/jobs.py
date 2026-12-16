from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_token
from app.db.models import ScheduledJob
from app.schemas.job import JobCreate, JobRead, ScheduleCreate, ScheduleRead
from app.services.jobs import JobService, list_jobs

router = APIRouter(prefix="/jobs", tags=["jobs"], dependencies=[Depends(require_token)])


@router.post("", response_model=JobRead)
async def create_job(body: JobCreate, db: AsyncSession = Depends(get_db)) -> JobRead:
    job = await JobService(db).enqueue(
        kind=body.kind,
        payload=body.payload,
        priority=body.priority,
        run_after=body.run_after,
        missed_policy=body.missed_policy,
    )
    return JobRead.model_validate(job)


@router.get("", response_model=list[JobRead])
async def get_jobs(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
) -> list[JobRead]:
    rows = await list_jobs(db, status=status, limit=limit)
    return [JobRead.model_validate(r) for r in rows]


@router.get("/{job_id}", response_model=JobRead)
async def get_job(job_id: str, db: AsyncSession = Depends(get_db)) -> JobRead:
    job = await JobService(db).get(job_id)
    return JobRead.model_validate(job)


@router.post("/{job_id}/cancel", response_model=JobRead)
async def cancel_job(job_id: str, db: AsyncSession = Depends(get_db)) -> JobRead:
    job = await JobService(db).cancel(job_id)
    return JobRead.model_validate(job)


@router.post("/schedules", response_model=ScheduleRead)
async def create_schedule(
    body: ScheduleCreate, db: AsyncSession = Depends(get_db)
) -> ScheduleRead:
    row = ScheduledJob(
        kind=body.kind,
        payload=body.payload,
        timezone=body.timezone,
        rrule=body.rrule,
        next_run_at=body.next_run_at,
        missed_policy=body.missed_policy,
    )
    db.add(row)
    await db.flush()
    return ScheduleRead.model_validate(row)
