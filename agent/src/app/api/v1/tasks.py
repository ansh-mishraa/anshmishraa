from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Path, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_token
from app.schemas.history import HistoryRead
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


@router.get("", response_model=list[TaskRead])
async def list_tasks(
    q: str | None = Query(default=None, description="Search text. Leave empty to list all tasks."),
    status: str | None = Query(default=None, description="Only tasks with this status."),
    deleted: bool = Query(default=False, description="true = show the trash (soft-deleted tasks)."),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> list[TaskRead]:
    return await TaskService(db).list_tasks(
        q=q, deleted=deleted, status=status, limit=limit, offset=offset
    )


@router.get("/{task_id}", response_model=TaskRead)
async def get_task(task_id: str, db: AsyncSession = Depends(get_db)) -> TaskRead:
    return await TaskService(db).get(task_id)


@router.patch("/{task_id}", response_model=TaskRead)
async def update_task(
    task_id: str, body: TaskUpdate, db: AsyncSession = Depends(get_db)
) -> TaskRead:
    return await TaskService(db).update(task_id, body)


@router.delete("/{task_id}", status_code=204)
async def delete_task(task_id: str, db: AsyncSession = Depends(get_db)) -> None:
    """Soft delete: moves the task to the trash."""
    await TaskService(db).delete(task_id)


@router.post("/{task_id}/undelete", response_model=TaskRead)
async def undelete_task(task_id: str, db: AsyncSession = Depends(get_db)) -> TaskRead:
    return await TaskService(db).undelete(task_id)


@router.get("/{task_id}/history", response_model=list[HistoryRead])
async def task_history(task_id: str, db: AsyncSession = Depends(get_db)) -> list[HistoryRead]:
    return await TaskService(db).history(task_id)


@router.post("/{task_id}/restore/{version}", response_model=TaskRead)
async def restore_task(
    task_id: str,
    version: int = Path(
        description="A `version` number taken from GET /tasks/{task_id}/history (1 = original)."
    ),
    db: AsyncSession = Depends(get_db),
) -> TaskRead:
    """Bring back the task as saved at `version`. Works on deleted tasks too."""
    return await TaskService(db).restore(task_id, version)
