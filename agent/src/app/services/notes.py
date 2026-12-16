from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories import NoteRepository
from app.schemas.history import HistoryRead
from app.schemas.note import NoteCreate, NoteRead, NoteUpdate
from app.services.hooks import emit_hook


class NoteService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = NoteRepository(session)

    async def create(self, data: NoteCreate) -> NoteRead:
        note = await self.repo.create(title=data.title, body=data.body)
        emit_hook("note.created", {"id": note.id})
        return NoteRead.model_validate(note)

    async def get(self, note_id: str, *, include_deleted: bool = False) -> NoteRead:
        note = await self.repo.get(note_id, include_deleted=include_deleted)
        return NoteRead.model_validate(note)

    async def update(self, note_id: str, data: NoteUpdate) -> NoteRead:
        note = await self.repo.update(
            note_id,
            expected_version=data.expected_version,
            title=data.title,
            body=data.body,
        )
        emit_hook("note.updated", {"id": note.id, "version": note.version})
        return NoteRead.model_validate(note)

    async def delete(self, note_id: str) -> None:
        await self.repo.delete(note_id)
        emit_hook("note.deleted", {"id": note_id})

    async def undelete(self, note_id: str) -> NoteRead:
        note = await self.repo.undelete(note_id)
        emit_hook("note.restored", {"id": note.id, "version": note.version})
        return NoteRead.model_validate(note)

    async def list_notes(
        self,
        *,
        q: str | None = None,
        deleted: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> list[NoteRead]:
        """No `q` = plain listing (paged). With `q` = full-text search."""
        if q and q.strip():
            rows = await self.repo.search(q.strip(), deleted=deleted, limit=limit)
        else:
            rows = await self.repo.list_notes(deleted=deleted, limit=limit, offset=offset)
        return [NoteRead.model_validate(n) for n in rows]

    async def history(self, note_id: str) -> list[HistoryRead]:
        await self.repo.get(note_id, include_deleted=True)  # 404 if it never existed
        return [HistoryRead.model_validate(r) for r in await self.repo.history(note_id)]

    async def restore(self, note_id: str, to_version: int) -> NoteRead:
        note = await self.repo.restore(note_id, to_version)
        emit_hook("note.restored", {"id": note.id, "version": note.version})
        return NoteRead.model_validate(note)

    async def search(self, query: str) -> list[NoteRead]:
        return await self.list_notes(q=query)
