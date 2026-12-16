from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.history import append_history, list_history
from app.db.models import Note
from app.db.versioned import versioned_update
from app.errors import ConflictError, NotFoundError
from app.observability import get_observability


def note_snapshot(note: Note) -> dict[str, Any]:
    return {
        "id": note.id,
        "title": note.title,
        "body": note.body,
        "version": note.version,
        "deleted": note.deleted_at is not None,
    }


class NoteRepository:
    """Notes with optimistic versions, full change history and soft delete.

    Deleting only sets `deleted_at` (and bumps the version); the row, its history and its
    search entry stay, so it can be brought back with `undelete` or `restore`.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, *, title: str, body: str) -> Note:
        with get_observability().span("db.notes.create"):
            note = Note(title=title, body=body)
            self.session.add(note)
            await self.session.flush()
            await self._refresh_search(note.id)
            await self.session.refresh(note)
            await self._log(note, "create")
            return note

    async def get(self, note_id: str, *, include_deleted: bool = False) -> Note:
        note = await self.session.get(Note, note_id)
        if note is None or (note.deleted_at is not None and not include_deleted):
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
            note = await self.get(note_id)  # a deleted note cannot be edited; restore it first
            values: dict[str, Any] = {}
            if title is not None:
                values["title"] = title
            if body is not None:
                values["body"] = body
            await versioned_update(
                self.session, Note, note, values, expected_version=expected_version, label="Note"
            )
            await self._refresh_search(note.id)
            await self._log(note, "update")
            return note

    async def delete(self, note_id: str) -> Note:
        """Soft delete: hide the note. Reversible with `undelete` / `restore`."""
        note = await self.get(note_id)
        await versioned_update(
            self.session, Note, note, {"deleted_at": datetime.now(timezone.utc)}, label="Note"
        )
        await self._log(note, "delete")
        return note

    async def undelete(self, note_id: str) -> Note:
        note = await self.get(note_id, include_deleted=True)
        if note.deleted_at is None:
            raise ConflictError(f"Note {note_id} is not deleted")
        await versioned_update(self.session, Note, note, {"deleted_at": None}, label="Note")
        await self._log(note, "undelete")
        return note

    async def list_notes(
        self, *, deleted: bool = False, limit: int = 50, offset: int = 0
    ) -> list[Note]:
        """Newest first. `deleted=True` lists the trash instead."""
        stmt = (
            select(Note)
            .where(self._deleted_filter(deleted))
            .order_by(Note.updated_at.desc(), Note.id)
            .limit(limit)
            .offset(offset)
        )
        return list(await self.session.scalars(stmt))

    async def search(
        self, query: str, *, deleted: bool = False, limit: int = 20
    ) -> list[Note]:
        ts_query = func.plainto_tsquery("english", query)
        result = await self.session.scalars(
            select(Note)
            .where(Note.search_vector.op("@@")(ts_query), self._deleted_filter(deleted))
            .order_by(func.ts_rank_cd(Note.search_vector, ts_query).desc())
            .limit(limit)
        )
        return list(result)

    async def history(self, note_id: str):
        return await list_history(self.session, "note", note_id)

    async def restore(self, note_id: str, to_version: int) -> Note:
        """Put the title/body of history version `to_version` back (and undelete if needed).

        History is never rewritten: this creates a NEW version holding the old content.
        """
        rows = await self.history(note_id)
        if not rows:
            raise NotFoundError(f"Note not found: {note_id}")
        match = next((r for r in rows if r.version == to_version), None)
        if match is None:
            have = ", ".join(str(r.version) for r in rows)
            raise NotFoundError(
                f"No version {to_version} for note {note_id}. Available versions: {have}"
            )
        snap = match.snapshot
        note = await self.get(note_id, include_deleted=True)
        await versioned_update(
            self.session,
            Note,
            note,
            {"title": snap["title"], "body": snap["body"], "deleted_at": None},
            label="Note",
        )
        await self._refresh_search(note.id)
        await self._log(note, f"restore:{to_version}")
        return note

    # -- helpers -------------------------------------------------------------

    @staticmethod
    def _deleted_filter(deleted: bool):
        return Note.deleted_at.is_not(None) if deleted else Note.deleted_at.is_(None)

    async def _log(self, note: Note, reason: str) -> None:
        await append_history(
            self.session,
            entity_type="note",
            entity_id=note.id,
            version=note.version,
            snapshot=note_snapshot(note),
            reason=reason,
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
