from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_token
from app.schemas.calendar_event import (
    CalendarEventCreate,
    CalendarEventRead,
    CalendarEventUpdate,
)
from app.services.calendar import CalendarService

router = APIRouter(prefix="/calendar", tags=["calendar"], dependencies=[Depends(require_token)])


@router.post("/events", response_model=CalendarEventRead, status_code=201)
async def create_event(
    body: CalendarEventCreate, db: AsyncSession = Depends(get_db)
) -> CalendarEventRead:
    return await CalendarService(db).create(body)


@router.get("/events", response_model=list[CalendarEventRead])
async def list_events(
    deleted: bool = Query(default=False, description="true = show the trash (soft-deleted events)."),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> list[CalendarEventRead]:
    return await CalendarService(db).list_events(deleted=deleted, limit=limit, offset=offset)


@router.delete("/events/{event_id}", status_code=204)
async def delete_event(event_id: str, db: AsyncSession = Depends(get_db)) -> None:
    """Soft delete: the event and its occurrences disappear; undo with `/undelete`."""
    await CalendarService(db).delete(event_id)


@router.post("/events/{event_id}/undelete", response_model=CalendarEventRead)
async def undelete_event(event_id: str, db: AsyncSession = Depends(get_db)) -> CalendarEventRead:
    return await CalendarService(db).undelete(event_id)


@router.get("/events/{event_id}", response_model=CalendarEventRead)
async def get_event(event_id: str, db: AsyncSession = Depends(get_db)) -> CalendarEventRead:
    return await CalendarService(db).get(event_id)


@router.patch("/events/{event_id}", response_model=CalendarEventRead)
async def update_event(
    event_id: str, body: CalendarEventUpdate, db: AsyncSession = Depends(get_db)
) -> CalendarEventRead:
    return await CalendarService(db).update(event_id, body)


@router.get("/occurrences")
async def list_occurrences(
    start: datetime = Query(...),
    end: datetime = Query(...),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    return await CalendarService(db).list_between(start, end)
