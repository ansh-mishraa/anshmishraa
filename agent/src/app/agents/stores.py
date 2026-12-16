"""Persistence behind the meeting graph (Postgres via SQLAlchemy + the M3 task service)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.meetings import Action, fingerprint
from app.db.models import Commitment, MemoryBlock, MemoryFact, Meeting
from app.errors import NotFoundError
from app.schemas.task import TaskCreate, TaskUpdate
from app.services.tasks import TaskService


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def commitment_dict(c: Commitment) -> dict[str, Any]:
    return {
        "id": c.id, "owner": c.owner, "text": c.text, "due": c.due, "status": c.status,
        "mentions": c.mentions, "meeting_id": c.meeting_id, "task_id": c.task_id,
        "history": c.history, "speaker": c.speaker, "quote": c.quote,
    }


class DbMeetingStore:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.tasks = TaskService(session)

    async def save_meeting(self, rec: dict[str, Any]) -> tuple[str, bool]:
        """Idempotent on the transcript hash: the same transcript is one meeting."""
        existing = await self.session.scalar(select(Meeting).where(Meeting.transcript_sha == rec["transcript_sha"]))
        if existing is not None:
            return existing.id, False
        meeting = Meeting(**rec)
        self.session.add(meeting)
        await self.session.flush()
        return meeting.id, True

    async def open_commitments(self) -> list[dict[str, Any]]:
        rows = await self.session.scalars(select(Commitment).where(Commitment.status == "open"))
        return [commitment_dict(c) for c in rows]

    async def all_commitments(self) -> list[dict[str, Any]]:
        rows = await self.session.scalars(select(Commitment))
        return [commitment_dict(c) for c in rows]

    async def recent_meetings(self, series_key: str, limit: int) -> list[dict[str, Any]]:
        stmt = select(Meeting).order_by(Meeting.held_on.desc().nulls_last(), Meeting.created_at.desc()).limit(limit)
        if series_key:
            stmt = stmt.where(Meeting.series_key == series_key)
        rows = list(await self.session.scalars(stmt))
        rows.reverse()
        return [
            {"id": m.id, "title": m.title, "held_on": m.held_on, "topics": m.topics, "participants": m.participants}
            for m in rows
        ]

    # -- commitments ---------------------------------------------------------

    async def apply_actions(self, meeting_id: str, series_key: str, actions: list[Action]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for a in actions:
            out.append(await self._apply(meeting_id, series_key, a))
        await self.session.flush()
        return out

    async def _apply(self, meeting_id: str, series_key: str, a: Action) -> dict[str, Any]:
        item = a.item
        base = {"action": a.kind, "owner": item["owner"], "text": item["text"], "due": item["due"],
                "speaker": item["speaker"], "quote": item["quote"], "needs_clarification": item["vague"]}
        if a.kind == "unmatched_completion":
            return base
        if a.kind == "created":
            fp = fingerprint(item["owner"], item["text"])
            c = await self.session.scalar(select(Commitment).where(Commitment.fingerprint == fp))
            if c is None:
                c = Commitment(
                    fingerprint=fp, meeting_id=meeting_id, owner=item["owner"], text=item["text"], due=item["due"],
                    quote=item["quote"], speaker=item["speaker"], status="open", mentions=1,
                    history=[{"meeting_id": meeting_id, "event": "opened", "at": _now()}],
                )
                self.session.add(c)
                await self.session.flush()
            else:
                base["action"] = "unchanged"  # same promise already recorded (e.g. the transcript was re-run)
            await self._ensure_task(c, series_key)
            return {**base, "commitment_id": c.id, "task_id": c.task_id}

        c = await self.session.get(Commitment, a.matched["id"])  # type: ignore[index]
        if c is None:
            raise NotFoundError(f"Commitment vanished: {a.matched['id']}")  # type: ignore[index]
        if any(h.get("meeting_id") == meeting_id for h in c.history):
            return {**base, "action": "unchanged", "commitment_id": c.id, "task_id": c.task_id}
        entry: dict[str, Any] = {"meeting_id": meeting_id, "event": a.kind, "at": _now(), "quote": item["quote"]}
        if a.kind == "restated":
            c.mentions += 1
            if c.due is None and item["due"]:
                c.due = item["due"]
        elif a.kind == "reassigned":
            entry["from"], c.owner = c.owner, item["owner"]
            await self._update_task(c, title=f"{c.owner}: {c.text}"[:480])
        elif a.kind == "closed":
            c.status, c.closed_meeting_id = "closed", meeting_id
            await self._update_task(c, status="done")
        c.history = [*c.history, entry]
        return {**base, "commitment_id": c.id, "task_id": c.task_id, "owner": c.owner}

    # -- tasks (one per commitment, never two) --------------------------------

    async def _ensure_task(self, c: Commitment, series_key: str) -> None:
        if c.task_id:
            return
        due = f"Due: {c.due}. " if c.due else "No due date was stated - confirm one. "
        task = await self.tasks.create(
            TaskCreate(
                title=f"{c.owner}: {c.text}"[:480],
                description=f"{due}Promised by {c.speaker or c.owner} in a meeting. \"{c.quote}\"",
                project_key=series_key or None,
            )
        )
        c.task_id = task.id

    async def _update_task(self, c: Commitment, **fields: Any) -> None:
        if not c.task_id:
            return
        try:
            task = await self.tasks.get(c.task_id)
            await self.tasks.update(c.task_id, TaskUpdate(expected_version=task.version, **fields))
        except NotFoundError:
            pass  # the user deleted the task; the commitment itself stays tracked

    # -- reads and manual changes for the API ---------------------------------

    async def list_meetings(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = await self.session.scalars(
            select(Meeting).order_by(Meeting.held_on.desc().nulls_last(), Meeting.created_at.desc()).limit(min(limit, 200))
        )
        return [
            {"id": m.id, "title": m.title, "series_key": m.series_key, "held_on": m.held_on, "source": m.source,
             "participants": m.participants, "summary": m.summary, "decisions": m.decisions, "topics": m.topics,
             "run_id": m.run_id}
            for m in rows
        ]

    async def list_commitments(self, status: str | None = None) -> list[dict[str, Any]]:
        stmt = select(Commitment).order_by(Commitment.created_at)
        if status:
            stmt = stmt.where(Commitment.status == status)
        return [commitment_dict(c) for c in await self.session.scalars(stmt)]

    async def close_commitment(self, commitment_id: str) -> dict[str, Any]:
        """The user says it is done (also marks the linked task done)."""
        c = await self.session.get(Commitment, commitment_id)
        if c is None:
            raise NotFoundError(f"Commitment not found: {commitment_id}")
        if c.status != "closed":
            c.status = "closed"
            c.history = [*c.history, {"event": "closed_by_user", "at": _now()}]
            await self._update_task(c, status="done")
            await self.session.flush()
        return commitment_dict(c)

_FACT_FIELDS = (
    "id", "key", "value", "statement", "status", "confidence", "pinned", "last_confirmed_at",
    "expires_at", "superseded_by", "flags", "sources", "history",
)


class DbMemoryStore:
    """Memory facts in Postgres. Changes are committed by the service, never half-way."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _dict(row: MemoryFact) -> dict[str, Any]:
        return {name: getattr(row, name) for name in _FACT_FIELDS}

    async def list_facts(self, statuses: tuple[str, ...] | None) -> list[dict[str, Any]]:
        stmt = select(MemoryFact).order_by(MemoryFact.created_at)
        if statuses:
            stmt = stmt.where(MemoryFact.status.in_(statuses))
        return [self._dict(r) for r in await self.session.scalars(stmt)]

    async def get(self, fact_id: str) -> dict[str, Any] | None:
        row = await self.session.get(MemoryFact, fact_id)
        return self._dict(row) if row else None

    async def save(self, fact: dict[str, Any]) -> None:
        row = await self.session.get(MemoryFact, fact["id"])
        if row is None:
            self.session.add(MemoryFact(**{k: fact[k] for k in _FACT_FIELDS}))
        else:
            for k in _FACT_FIELDS:
                setattr(row, k, fact[k])
        await self.session.flush()

    async def delete(self, fact_id: str) -> None:
        row = await self.session.get(MemoryFact, fact_id)
        if row is not None:
            await self.session.delete(row)
            await self.session.flush()

    async def is_blocked(self, fingerprint: str) -> bool:
        return await self.session.get(MemoryBlock, fingerprint) is not None

    async def block(self, fingerprint: str) -> None:
        if await self.session.get(MemoryBlock, fingerprint) is None:
            self.session.add(MemoryBlock(fingerprint=fingerprint))
            await self.session.flush()

    async def commit(self) -> None:
        await self.session.commit()
