from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from dateutil.rrule import rrulestr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import CalendarEvent
from app.errors import ConflictError, NotFoundError
from app.schemas.calendar_event import (
    CalendarEventCreate,
    CalendarEventRead,
    CalendarEventUpdate,
)
from app.services.hooks import emit_hook


class CalendarService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, data: CalendarEventCreate) -> CalendarEventRead:
        event = CalendarEvent(
            title=data.title,
            description=data.description,
            starts_at=data.starts_at,
            ends_at=data.ends_at,
            timezone=data.timezone,
            rrule=data.rrule,
            exdates_json=data.exdates_json,
        )
        self.session.add(event)
        await self.session.flush()
        await self.session.refresh(event)
        emit_hook("event.created", {"id": event.id})
        return CalendarEventRead.model_validate(event)

    async def _load(self, event_id: str, *, include_deleted: bool = False) -> CalendarEvent:
        event = await self.session.get(CalendarEvent, event_id)
        if event is None or (event.deleted_at is not None and not include_deleted):
            raise NotFoundError(f"Event not found: {event_id}")
        return event

    async def get(self, event_id: str) -> CalendarEventRead:
        return CalendarEventRead.model_validate(await self._load(event_id))

    async def delete(self, event_id: str) -> None:
        """Soft delete: hide the event (and all its occurrences). Reversible."""
        event = await self._load(event_id)
        event.deleted_at = datetime.now(ZoneInfo("UTC"))
        event.version += 1
        await self.session.flush()
        emit_hook("event.deleted", {"id": event_id})

    async def undelete(self, event_id: str) -> CalendarEventRead:
        event = await self._load(event_id, include_deleted=True)
        if event.deleted_at is None:
            raise ConflictError(f"Event {event_id} is not deleted")
        event.deleted_at = None
        event.version += 1
        await self.session.flush()
        await self.session.refresh(event)
        emit_hook("event.restored", {"id": event.id, "version": event.version})
        return CalendarEventRead.model_validate(event)

    async def list_events(
        self, *, deleted: bool = False, limit: int = 50, offset: int = 0
    ) -> list[CalendarEventRead]:
        flag = CalendarEvent.deleted_at.is_not(None) if deleted else CalendarEvent.deleted_at.is_(None)
        rows = await self.session.scalars(
            select(CalendarEvent)
            .where(flag)
            .order_by(CalendarEvent.starts_at, CalendarEvent.id)
            .limit(limit)
            .offset(offset)
        )
        return [CalendarEventRead.model_validate(e) for e in rows]

    async def update(self, event_id: str, data: CalendarEventUpdate) -> CalendarEventRead:
        event = await self._load(event_id)
        if event.version != data.expected_version:
            raise ConflictError(
                f"Event {event_id} version conflict (expected {data.expected_version})"
            )
        for field in ("title", "description", "starts_at", "ends_at", "timezone", "rrule", "exdates_json"):
            value = getattr(data, field)
            if value is not None:
                setattr(event, field, value)
        event.version += 1
        await self.session.flush()
        await self.session.refresh(event)
        emit_hook("event.updated", {"id": event.id, "version": event.version})
        return CalendarEventRead.model_validate(event)

    async def list_between(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        rows = list(await self.session.scalars(select(CalendarEvent).where(CalendarEvent.deleted_at.is_(None))))
        occurrences: list[dict[str, Any]] = []
        for event in rows:
            occurrences.extend(self._expand(event, start, end))
        occurrences.sort(key=lambda x: x["starts_at"])
        return occurrences

    def _expand(
        self, event: CalendarEvent, window_start: datetime, window_end: datetime
    ) -> list[dict[str, Any]]:
        tz = ZoneInfo(event.timezone)
        start = event.starts_at.astimezone(tz) if event.starts_at.tzinfo else event.starts_at.replace(tzinfo=tz)
        end = event.ends_at.astimezone(tz) if event.ends_at.tzinfo else event.ends_at.replace(tzinfo=tz)
        duration = end - start
        exdates = set()
        if event.exdates_json and isinstance(event.exdates_json, dict):
            for raw in event.exdates_json.get("dates", []):
                exdates.add(raw)

        if not event.rrule:
            if window_start <= start <= window_end:
                return [
                    {
                        "id": event.id,
                        "title": event.title,
                        "starts_at": start.isoformat(),
                        "ends_at": end.isoformat(),
                        "timezone": event.timezone,
                    }
                ]
            return []

        rule = rrulestr(event.rrule, dtstart=start)
        out: list[dict[str, Any]] = []
        for occ in rule.between(window_start, window_end, inc=True):
            if occ.isoformat() in exdates:
                continue
            out.append(
                {
                    "id": event.id,
                    "title": event.title,
                    "starts_at": occ.isoformat(),
                    "ends_at": (occ + duration).isoformat(),
                    "timezone": event.timezone,
                }
            )
        return out
