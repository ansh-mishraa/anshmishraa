from __future__ import annotations

from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.history import append_history, list_history
from app.db.models import Note
from app.errors import ConflictError, NotFoundError
from app.observability import get_observability


def note_snapshot(note: Note) -> dict[str, Any]:
    return {
        "id": note.id,
        "title": note.title,
        "body": note.body,
        "version": note.version,
    }


class NoteRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, *, title: str, body: str) -> Note:
        with get_observability().span("db.notes.create"):
            note = Note(title=title, body=body)
            self.session.add(note)
            await self.session.flush()
            await self._refresh_search(note.id)
            await self.session.refresh(note)
            await append_history(
                self.session,
                entity_type="note",
                entity_id=note.id,
                version=note.version,
                snapshot=note_snapshot(note),
                reason="create",
            )
            return note

    async def get(self, note_id: str) -> Note:
        note = await self.session.get(Note, note_id)
        if note is None:
            raise NotFoundError(f"Note not found: {note_id}")
        return note

    async def update(
        self,
        note_id: str,
        *,
        expected_version: int,
        title: str | None = None,
        body: str | None = None,
    ) -> Note:
        with get_observability().span("db.notes.update"):
            values: dict[str, Any] = {"version": expected_version + 1}
            if title is not None:
                values["title"] = title
            if body is not None:
                values["body"] = body
            result = await self.session.execute(
                update(Note)
                .where(Note.id == note_id, Note.version == expected_version)
                .values(**values)
            )
            if result.rowcount == 0:
                raise ConflictError(
                    f"Note {note_id} version conflict (expected {expected_version})"
                )
            await self._refresh_search(note_id)
            note = await self.get(note_id)
            await append_history(
                self.session,
                entity_type="note",
                entity_id=note.id,
                version=note.version,
                snapshot=note_snapshot(note),
                reason="update",
            )
            return note

    async def delete(self, note_id: str) -> None:
        note = await self.get(note_id)
        await append_history(
            self.session,
            entity_type="note",
            entity_id=note.id,
            version=note.version,
            snapshot=note_snapshot(note),
            reason="delete",
        )
        await self.session.delete(note)

    async def search(self, query: str, *, limit: int = 20) -> list[Note]:
        ts_query = func.plainto_tsquery("english", query)
        result = await self.session.scalars(
            select(Note)
            .where(Note.search_vector.op("@@")(ts_query))
            .order_by(func.ts_rank_cd(Note.search_vector, ts_query).desc())
            .limit(limit)
        )
        return list(result)

    async def history(self, note_id: str):
        return await list_history(self.session, "note", note_id)

    async def restore(self, note_id: str, to_version: int) -> Note:
        rows = await self.history(note_id)
        match = next((r for r in rows if r.version == to_version), None)
        if match is None:
            raise NotFoundError(f"No history version {to_version} for note {note_id}")
        snap = match.snapshot
        note = await self.get(note_id)
        return await self.update(
            note_id,
            expected_version=note.version,
            title=snap["title"],
            body=snap["body"],
        )

    async def _refresh_search(self, note_id: str) -> None:
        await self.session.execute(
            text(
                """
                UPDATE notes
                SET search_vector =
                    to_tsvector('english', coalesce(title, '') || ' ' || coalesce(body, ''))
                WHERE id = :id
                """
            ),
            {"id": note_id},
        )
