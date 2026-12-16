from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories import TaskRepository
from app.schemas.history import HistoryRead
from app.schemas.task import TaskCreate, TaskRead, TaskUpdate
from app.services.hooks import emit_hook


class TaskService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = TaskRepository(session)

    async def create(self, data: TaskCreate) -> TaskRead:
        task = await self.repo.create(
            title=data.title,
            description=data.description,
            status=data.status,
            project_key=data.project_key,
        )
        emit_hook("task.created", {"id": task.id, "status": task.status})
        return TaskRead.model_validate(task)

    async def get(self, task_id: str) -> TaskRead:
        return TaskRead.model_validate(await self.repo.get(task_id))

    async def update(self, task_id: str, data: TaskUpdate) -> TaskRead:
        task = await self.repo.update(
            task_id,
            expected_version=data.expected_version,
            title=data.title,
            description=data.description,
            status=data.status,
        )
        emit_hook("task.updated", {"id": task.id, "status": task.status})
        return TaskRead.model_validate(task)

    async def delete(self, task_id: str) -> None:
        await self.repo.delete(task_id)
        emit_hook("task.deleted", {"id": task_id})

    async def undelete(self, task_id: str) -> TaskRead:
        task = await self.repo.undelete(task_id)
        emit_hook("task.restored", {"id": task.id, "version": task.version})
        return TaskRead.model_validate(task)

    async def list_tasks(
        self,
        *,
        q: str | None = None,
        deleted: bool = False,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TaskRead]:
        """No `q` = plain listing (paged, optional status). With `q` = full-text search."""
        if q and q.strip():
            rows = await self.repo.search(q.strip(), deleted=deleted, limit=limit)
        else:
            rows = await self.repo.list_tasks(
                deleted=deleted, status=status, limit=limit, offset=offset
            )
        return [TaskRead.model_validate(t) for t in rows]

    async def search(self, query: str) -> list[TaskRead]:
        return await self.list_tasks(q=query)

    async def history(self, task_id: str) -> list[HistoryRead]:
        await self.repo.get(task_id, include_deleted=True)  # 404 if it never existed
        return [HistoryRead.model_validate(r) for r in await self.repo.history(task_id)]

    async def restore(self, task_id: str, to_version: int) -> TaskRead:
        task = await self.repo.restore(task_id, to_version)
        emit_hook("task.restored", {"id": task.id, "version": task.version})
        return TaskRead.model_validate(task)
