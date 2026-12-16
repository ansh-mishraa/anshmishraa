from __future__ import annotations

from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.history import append_history
from app.db.models import Task
from app.errors import ConflictError, NotFoundError
from app.observability import get_observability


def task_snapshot(task: Task) -> dict[str, Any]:
    return {
        "id": task.id,
        "title": task.title,
        "description": task.description,
        "status": task.status,
        "project_key": task.project_key,
        "version": task.version,
    }


class TaskRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        title: str,
        description: str = "",
        status: str = "open",
        project_key: str | None = None,
    ) -> Task:
        with get_observability().span("db.tasks.create"):
            task = Task(
                title=title,
                description=description,
                status=status,
                project_key=project_key,
            )
            self.session.add(task)
            await self.session.flush()
            await self._refresh_search(task.id)
            await self.session.refresh(task)
            await append_history(
                self.session,
                entity_type="task",
                entity_id=task.id,
                version=task.version,
                snapshot=task_snapshot(task),
                reason="create",
            )
            return task

    async def get(self, task_id: str) -> Task:
        task = await self.session.get(Task, task_id)
        if task is None:
            raise NotFoundError(f"Task not found: {task_id}")
        return task

    async def update(
        self,
        task_id: str,
        *,
        expected_version: int,
        title: str | None = None,
        description: str | None = None,
        status: str | None = None,
    ) -> Task:
        values: dict[str, Any] = {"version": expected_version + 1}
        if title is not None:
            values["title"] = title
        if description is not None:
            values["description"] = description
        if status is not None:
            values["status"] = status
        result = await self.session.execute(
            update(Task)
            .where(Task.id == task_id, Task.version == expected_version)
            .values(**values)
        )
        if result.rowcount == 0:
            raise ConflictError(
                f"Task {task_id} version conflict (expected {expected_version})"
            )
        await self._refresh_search(task_id)
        task = await self.get(task_id)
        await append_history(
            self.session,
            entity_type="task",
            entity_id=task.id,
            version=task.version,
            snapshot=task_snapshot(task),
            reason="update",
        )
        return task

    async def search(self, query: str, *, limit: int = 20) -> list[Task]:
        ts_query = func.plainto_tsquery("english", query)
        result = await self.session.scalars(
            select(Task)
            .where(Task.search_vector.op("@@")(ts_query))
            .order_by(func.ts_rank_cd(Task.search_vector, ts_query).desc())
            .limit(limit)
        )
        return list(result)

    async def _refresh_search(self, task_id: str) -> None:
        await self.session.execute(
            text(
                """
                UPDATE tasks
                SET search_vector =
                    to_tsvector(
                        'english',
                        coalesce(title, '') || ' ' || coalesce(description, '')
                    )
                WHERE id = :id
                """
            ),
            {"id": task_id},
        )
