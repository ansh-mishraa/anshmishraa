from __future__ import annotations

from fastapi import APIRouter, Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_token
from app.schemas.task import TaskCreate, TaskRead, TaskUpdate
from app.services.idempotency import get_cached, put_cached
from app.services.tasks import TaskService

router = APIRouter(prefix="/tasks", tags=["tasks"], dependencies=[Depends(require_token)])


@router.post("", response_model=TaskRead, status_code=201)
async def create_task(
    body: TaskCreate,
    db: AsyncSession = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> TaskRead:
    if idempotency_key:
        cached = get_cached(f"task:{idempotency_key}")
        if cached is not None:
            return TaskRead.model_validate(cached)
    result = await TaskService(db).create(body)
    if idempotency_key:
        put_cached(f"task:{idempotency_key}", result.model_dump(mode="json"))
    return result


@router.get("/{task_id}", response_model=TaskRead)
async def get_task(task_id: str, db: AsyncSession = Depends(get_db)) -> TaskRead:
    return await TaskService(db).get(task_id)


@router.patch("/{task_id}", response_model=TaskRead)
async def update_task(
    task_id: str, body: TaskUpdate, db: AsyncSession = Depends(get_db)
) -> TaskRead:
    return await TaskService(db).update(task_id, body)


@router.get("", response_model=list[TaskRead])
async def search_tasks(q: str, db: AsyncSession = Depends(get_db)) -> list[TaskRead]:
    return await TaskService(db).search(q)
