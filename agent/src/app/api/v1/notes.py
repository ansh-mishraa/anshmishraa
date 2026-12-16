from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Path, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_token
from app.schemas.history import HistoryRead
from app.schemas.note import NoteCreate, NoteRead, NoteUpdate
from app.services.cache import get_cache
from app.services.idempotency import get_cached, put_cached
from app.services.notes import NoteService

router = APIRouter(prefix="/notes", tags=["notes"], dependencies=[Depends(require_token)])

_CACHE_PREFIX = "notes:"


@router.post("", response_model=NoteRead, status_code=201)
async def create_note(
    body: NoteCreate,
    db: AsyncSession = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> NoteRead:
    if idempotency_key:
        cached = get_cached(f"note:{idempotency_key}")
        if cached is not None:
            return NoteRead.model_validate(cached)
    result = await NoteService(db).create(body)
    get_cache().invalidate(_CACHE_PREFIX)
    if idempotency_key:
        put_cached(f"note:{idempotency_key}", result.model_dump(mode="json"))
    return result


@router.get("", response_model=list[NoteRead])
async def list_notes(
    q: str | None = Query(default=None, description="Search text. Leave empty to list all notes."),
    deleted: bool = Query(default=False, description="true = show the trash (soft-deleted notes)."),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> list[NoteRead]:
    cache = get_cache()
    key = f"{_CACHE_PREFIX}list:{q or ''}:{deleted}:{limit}:{offset}"
    hit = cache.get(key)
    if hit is not None:
        return [NoteRead.model_validate(x) for x in hit]
    rows = await NoteService(db).list_notes(q=q, deleted=deleted, limit=limit, offset=offset)
    cache.set(key, [r.model_dump(mode="json") for r in rows])
    return rows


@router.get("/{note_id}", response_model=NoteRead)
async def get_note(note_id: str, db: AsyncSession = Depends(get_db)) -> NoteRead:
    return await NoteService(db).get(note_id)


@router.patch("/{note_id}", response_model=NoteRead)
async def update_note(
    note_id: str, body: NoteUpdate, db: AsyncSession = Depends(get_db)
) -> NoteRead:
    result = await NoteService(db).update(note_id, body)
    get_cache().invalidate(_CACHE_PREFIX)
    return result


@router.delete("/{note_id}", status_code=204)
async def delete_note(note_id: str, db: AsyncSession = Depends(get_db)) -> None:
    """Soft delete: moves the note to the trash. Undo with `/undelete` or `/restore/{version}`."""
    await NoteService(db).delete(note_id)
    get_cache().invalidate(_CACHE_PREFIX)


@router.post("/{note_id}/undelete", response_model=NoteRead)
async def undelete_note(note_id: str, db: AsyncSession = Depends(get_db)) -> NoteRead:
    """Take a note out of the trash, unchanged."""
    result = await NoteService(db).undelete(note_id)
    get_cache().invalidate(_CACHE_PREFIX)
    return result


@router.get("/{note_id}/history", response_model=list[HistoryRead])
async def note_history(note_id: str, db: AsyncSession = Depends(get_db)) -> list[HistoryRead]:
    """Every saved version of the note (also works for deleted notes)."""
    return await NoteService(db).history(note_id)


@router.post("/{note_id}/restore/{version}", response_model=NoteRead)
async def restore_note(
    note_id: str,
    version: int = Path(
        description="A `version` number taken from GET /notes/{note_id}/history (1 = original)."
    ),
    db: AsyncSession = Depends(get_db),
) -> NoteRead:
    """Bring back the title/body saved at `version`. Works on deleted notes too.

    This creates a new version (history is never rewritten).
    """
    result = await NoteService(db).restore(note_id, version)
    get_cache().invalidate(_CACHE_PREFIX)
    return result
