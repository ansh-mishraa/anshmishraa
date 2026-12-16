from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories import TaskRepository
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

    async def search(self, query: str) -> list[TaskRead]:
        rows = await self.repo.search(query)
        return [TaskRead.model_validate(t) for t in rows]
