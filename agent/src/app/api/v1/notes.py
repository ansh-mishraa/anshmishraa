from __future__ import annotations

from fastapi import APIRouter, Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_token
from app.schemas.note import NoteCreate, NoteRead, NoteUpdate
from app.services.cache import get_cache
from app.services.idempotency import get_cached, put_cached
from app.services.notes import NoteService

router = APIRouter(prefix="/notes", tags=["notes"], dependencies=[Depends(require_token)])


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
    get_cache().invalidate("notes:")
    if idempotency_key:
        put_cached(f"note:{idempotency_key}", result.model_dump(mode="json"))
    return result


@router.get("/{note_id}", response_model=NoteRead)
async def get_note(note_id: str, db: AsyncSession = Depends(get_db)) -> NoteRead:
    return await NoteService(db).get(note_id)


@router.patch("/{note_id}", response_model=NoteRead)
async def update_note(
    note_id: str, body: NoteUpdate, db: AsyncSession = Depends(get_db)
) -> NoteRead:
    result = await NoteService(db).update(note_id, body)
    get_cache().invalidate("notes:")
    return result


@router.delete("/{note_id}", status_code=204)
async def delete_note(note_id: str, db: AsyncSession = Depends(get_db)) -> None:
    await NoteService(db).delete(note_id)
    get_cache().invalidate("notes:")


@router.get("", response_model=list[NoteRead])
async def search_notes(q: str, db: AsyncSession = Depends(get_db)) -> list[NoteRead]:
    cache = get_cache()
    key = f"notes:search:{q}"
    hit = cache.get(key)
    if hit is not None:
        return [NoteRead.model_validate(x) for x in hit]
    rows = await NoteService(db).search(q)
    cache.set(key, [r.model_dump(mode="json") for r in rows])
    return rows


@router.post("/{note_id}/restore/{version}", response_model=NoteRead)
async def restore_note(
    note_id: str, version: int, db: AsyncSession = Depends(get_db)
) -> NoteRead:
    return await NoteService(db).restore(note_id, version)
