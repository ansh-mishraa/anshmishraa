from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Note
from app.db.repositories import NoteRepository
from app.schemas.note import NoteCreate, NoteRead, NoteUpdate
from app.services.hooks import emit_hook


class NoteService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = NoteRepository(session)

    async def create(self, data: NoteCreate) -> NoteRead:
        note = await self.repo.create(title=data.title, body=data.body)
        emit_hook("note.created", {"id": note.id})
        return NoteRead.model_validate(note)

    async def get(self, note_id: str) -> NoteRead:
        return NoteRead.model_validate(await self.repo.get(note_id))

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

    async def search(self, query: str) -> list[NoteRead]:
        rows = await self.repo.search(query)
        return [NoteRead.model_validate(n) for n in rows]

    async def restore(self, note_id: str, to_version: int) -> NoteRead:
        note = await self.repo.restore(note_id, to_version)
        return NoteRead.model_validate(note)
