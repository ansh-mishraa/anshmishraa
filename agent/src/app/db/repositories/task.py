from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.history import append_history, list_history
from app.db.models import Task
from app.db.versioned import versioned_update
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
        "deleted": task.deleted_at is not None,
    }


class TaskRepository:
    """Tasks with optimistic versions, change history and soft delete (same rules as notes)."""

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
            await self._log(task, "create")
            return task

    async def get(self, task_id: str, *, include_deleted: bool = False) -> Task:
        task = await self.session.get(Task, task_id)
        if task is None or (task.deleted_at is not None and not include_deleted):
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
        task = await self.get(task_id)  # a deleted task cannot be edited; restore it first
        values: dict[str, Any] = {}
        if title is not None:
            values["title"] = title
        if description is not None:
            values["description"] = description
        if status is not None:
            values["status"] = status
        await versioned_update(
            self.session, Task, task, values, expected_version=expected_version, label="Task"
        )
        await self._refresh_search(task.id)
        await self._log(task, "update")
        return task

    async def delete(self, task_id: str) -> Task:
        """Soft delete: hide the task. Reversible with `undelete` / `restore`."""
        task = await self.get(task_id)
        await versioned_update(
            self.session, Task, task, {"deleted_at": datetime.now(timezone.utc)}, label="Task"
        )
        await self._log(task, "delete")
        return task

    async def undelete(self, task_id: str) -> Task:
        task = await self.get(task_id, include_deleted=True)
        if task.deleted_at is None:
            raise ConflictError(f"Task {task_id} is not deleted")
        await versioned_update(self.session, Task, task, {"deleted_at": None}, label="Task")
        await self._log(task, "undelete")
        return task

    async def list_tasks(
        self,
        *,
        deleted: bool = False,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Task]:
        stmt = select(Task).where(self._deleted_filter(deleted))
        if status:
            stmt = stmt.where(Task.status == status)
        stmt = stmt.order_by(Task.updated_at.desc(), Task.id).limit(limit).offset(offset)
        return list(await self.session.scalars(stmt))

    async def search(
        self, query: str, *, deleted: bool = False, limit: int = 20
    ) -> list[Task]:
        ts_query = func.plainto_tsquery("english", query)
        result = await self.session.scalars(
            select(Task)
            .where(Task.search_vector.op("@@")(ts_query), self._deleted_filter(deleted))
            .order_by(func.ts_rank_cd(Task.search_vector, ts_query).desc())
            .limit(limit)
        )
        return list(result)

    async def history(self, task_id: str):
        return await list_history(self.session, "task", task_id)

    async def restore(self, task_id: str, to_version: int) -> Task:
        """Put history version `to_version` back (and undelete if needed) as a NEW version."""
        rows = await self.history(task_id)
        if not rows:
            raise NotFoundError(f"Task not found: {task_id}")
        match = next((r for r in rows if r.version == to_version), None)
        if match is None:
            have = ", ".join(str(r.version) for r in rows)
            raise NotFoundError(
                f"No version {to_version} for task {task_id}. Available versions: {have}"
            )
        snap = match.snapshot
        task = await self.get(task_id, include_deleted=True)
        await versioned_update(
            self.session,
            Task,
            task,
            {
                "title": snap["title"],
                "description": snap["description"],
                "status": snap["status"],
                "project_key": snap.get("project_key"),
                "deleted_at": None,
            },
            label="Task",
        )
        await self._refresh_search(task.id)
        await self._log(task, f"restore:{to_version}")
        return task

    # -- helpers -------------------------------------------------------------

    @staticmethod
    def _deleted_filter(deleted: bool):
        return Task.deleted_at.is_not(None) if deleted else Task.deleted_at.is_(None)

    async def _log(self, task: Task, reason: str) -> None:
        await append_history(
            self.session,
            entity_type="task",
            entity_id=task.id,
            version=task.version,
            snapshot=task_snapshot(task),
            reason=reason,
        )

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
