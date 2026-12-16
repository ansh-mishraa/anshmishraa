from __future__ import annotations

import json
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import CalendarEvent, Conversation, MemoryItem, Note, Task
from app.db.repositories import MessageRepository, NoteRepository, TaskRepository
from app.paths import get_path_layout
from app.seed.discover import SeedFile, discover_seed_files, summarize
from app.seed.mirror import mirror_all, write_manifest


def _read_json(path: Path) -> Any | None:
    if not path.is_file():
        print(f"skip missing: {path}")
        return None
    if path.stat().st_size == 0:
        print(f"skip empty file: {path}")
        return None
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        print(f"skip blank file: {path}")
        return None
    return json.loads(text)


def _as_list(payload: Any) -> list[dict[str, Any]]:
    if payload is None:
        return []
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("notes", "tasks", "events", "items", "data"):
            if isinstance(payload.get(key), list):
                return [x for x in payload[key] if isinstance(x, dict)]
        return [payload]
    return []


def _seed_id(row: dict[str, Any], *, max_len: int = 32) -> str | None:
    raw = row.get("id")
    if raw is None:
        return None
    value = str(raw).strip()
    if not value or len(value) > max_len:
        return None
    return value


def _parse_dt(value: Any, *, tz_name: str = "Asia/Kolkata") -> datetime:
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip().replace("Z", "+00:00")
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            y, m, d = (int(p) for p in text.split("-"))
            return datetime(y, m, d, tzinfo=ZoneInfo(tz_name))
        dt = datetime.fromisoformat(text)

    if dt.tzinfo is None:
        try:
            dt = dt.replace(tzinfo=ZoneInfo(tz_name))
        except Exception:
            dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _parse_end(value: Any, *, start: datetime, tz_name: str, all_day: bool) -> datetime:
    if value is None:
        if all_day:
            return datetime.combine(start.date(), time(23, 59, 59), tzinfo=start.tzinfo)
        return start
    end = _parse_dt(value, tz_name=tz_name)
    if all_day and isinstance(value, str) and len(value.strip()) == 10:
        end = datetime.combine(end.date(), time(23, 59, 59), tzinfo=end.tzinfo)
    return end


def _recurrence_fields(row: dict[str, Any]) -> tuple[str | None, dict[str, Any] | None]:
    rec = row.get("recurrence")
    rrule: str | None = None
    exdates: dict[str, Any] | None = None

    if isinstance(rec, dict):
        raw_rrule = rec.get("rrule") or rec.get("rule")
        if raw_rrule:
            rrule = str(raw_rrule)
        extras: dict[str, Any] = {}
        if rec.get("exdates") is not None:
            extras["exdates"] = rec["exdates"]
        if rec.get("overrides") is not None:
            extras["overrides"] = rec["overrides"]
        if extras:
            exdates = extras
    elif isinstance(rec, str) and rec.strip():
        rrule = rec.strip()
    elif isinstance(rec, list) and rec:
        rrule = str(rec[0])

    if rrule is None:
        alt = row.get("rrule")
        if alt:
            rrule = str(alt)

    if exdates is None:
        raw_ex = row.get("exdates_json") or row.get("exceptions") or row.get("exdates")
        if isinstance(raw_ex, dict):
            exdates = raw_ex
        elif isinstance(raw_ex, list):
            exdates = {"exdates": raw_ex}

    return rrule, exdates


def inspect_seed(seed_root: Path) -> dict[str, Any]:
    """Full-tree inventory: every file + route."""
    files = discover_seed_files(seed_root)
    report = summarize(files)
    report["root"] = str(seed_root.resolve())
    # keep legacy quick counts for structured JSON
    report["structured"] = {
        "notes": next((f.bytes for f in files if f.route == "db.notes"), None),
        "tasks": next((f.bytes for f in files if f.route == "db.tasks"), None),
        "calendar": next((f.bytes for f in files if f.route == "db.calendar"), None),
        "conversations": sum(1 for f in files if f.route == "db.conversations"),
    }
    return report


async def clear_structured(session: AsyncSession) -> None:
    from sqlalchemy import text

    await session.execute(text("DELETE FROM messages"))
    await session.execute(text("DELETE FROM conversations"))
    await session.execute(text("DELETE FROM calendar_events"))
    await session.execute(text("DELETE FROM tasks"))
    await session.execute(text("DELETE FROM notes"))
    await session.execute(
        delete(MemoryItem).where(MemoryItem.source.in_(("seed.profile", "seed.feedback")))
    )
    await session.flush()


async def _upsert_memory(
    session: AsyncSession,
    *,
    key: str,
    value: str,
    source: str,
    confidence: float = 1.0,
) -> None:
    existing = await session.scalar(select(MemoryItem).where(MemoryItem.key == key))
    if existing is None:
        session.add(
            MemoryItem(key=key, value=value, source=source, confidence=confidence)
        )
    else:
        existing.value = value
        existing.source = source
        existing.confidence = confidence
    await session.flush()


async def load_notes(session: AsyncSession, seed_root: Path) -> int:
    payload = _read_json(seed_root / "notes" / "notes.json")
    if payload is None:
        return 0
    repo = NoteRepository(session)
    count = 0
    for row in _as_list(payload):
        title = str(row.get("title") or row.get("name") or "untitled")
        body = str(row.get("body") or row.get("content") or row.get("text") or "")
        note_id = _seed_id(row)
        if note_id:
            note = Note(id=note_id, title=title, body=body)
            session.add(note)
            await session.flush()
            await repo._refresh_search(note.id)
        else:
            await repo.create(title=title, body=body)
        count += 1
    return count


async def load_tasks(session: AsyncSession, seed_root: Path) -> int:
    payload = _read_json(seed_root / "tasks" / "tasks.json")
    if payload is None:
        return 0
    repo = TaskRepository(session)
    count = 0
    for row in _as_list(payload):
        title = str(row.get("title") or row.get("name") or "task").strip() or "task"
        description = str(row.get("description") or row.get("body") or "")
        status = str(row.get("status") or "open")
        project_key = row.get("project_key") or row.get("project") or row.get("projectId")
        project = str(project_key) if project_key else None
        task_id = _seed_id(row)
        if task_id:
            task = Task(
                id=task_id,
                title=title,
                description=description,
                status=status,
                project_key=project,
            )
            session.add(task)
            await session.flush()
            await repo._refresh_search(task.id)
        else:
            await repo.create(
                title=title,
                description=description,
                status=status,
                project_key=project,
            )
        count += 1
    return count


async def load_calendar(session: AsyncSession, seed_root: Path) -> int:
    payload = _read_json(seed_root / "calendar" / "events.json")
    if payload is None:
        return 0
    count = 0
    for row in _as_list(payload):
        title = str(row.get("title") or row.get("summary") or "event")
        description = str(
            row.get("description") or row.get("notes") or row.get("body") or ""
        )
        tz_name = str(row.get("timezone") or row.get("tz") or "Asia/Kolkata")
        starts_raw = row.get("starts_at") or row.get("start") or row.get("dtstart")
        ends_raw = row.get("ends_at") or row.get("end") or row.get("dtend")
        all_day = bool(row.get("all_day")) or (
            isinstance(starts_raw, str) and len(str(starts_raw).strip()) == 10
        )
        if not starts_raw:
            print(f"skip calendar row without start: {row.get('id') or title}")
            continue
        starts = _parse_dt(starts_raw, tz_name=tz_name)
        ends = _parse_end(ends_raw, start=starts, tz_name=tz_name, all_day=all_day)
        rrule, exdates = _recurrence_fields(row)
        event_id = _seed_id(row)
        kwargs: dict[str, Any] = {
            "title": title,
            "description": description,
            "starts_at": starts,
            "ends_at": ends,
            "timezone": tz_name,
            "rrule": rrule,
            "exdates_json": exdates,
        }
        if event_id:
            kwargs["id"] = event_id
        session.add(CalendarEvent(**kwargs))
        count += 1
    await session.flush()
    return count


async def load_conversations(session: AsyncSession, seed_root: Path) -> int:
    folder = seed_root / "conversations"
    if not folder.is_dir():
        print(f"skip missing: {folder}")
        return 0
    msg_repo = MessageRepository(session)
    count = 0
    for path in sorted(folder.glob("*.json")):
        if path.stat().st_size == 0:
            print(f"skip empty file: {path}")
            continue
        payload = _read_json(path)
        if not isinstance(payload, dict):
            continue
        title = str(payload.get("title") or payload.get("name") or path.stem)
        conv_id = _seed_id(payload)
        conversation = (
            Conversation(id=conv_id, title=title) if conv_id else Conversation(title=title)
        )
        session.add(conversation)
        await session.flush()
        messages = payload.get("messages") or payload.get("turns") or []
        if isinstance(messages, list):
            for msg in messages:
                if not isinstance(msg, dict):
                    continue
                role = str(msg.get("role") or msg.get("speaker") or "user")
                content = str(msg.get("content") or msg.get("text") or "")
                if not content:
                    continue
                await msg_repo.create(
                    conversation_id=conversation.id,
                    role=role,
                    content=content,
                )
        count += 1
    return count


async def load_profile_memory(session: AsyncSession, files: list[SeedFile]) -> int:
    count = 0
    for f in files:
        if f.route != "db.memory_profile" or f.bytes == 0:
            continue
        payload = _read_json(f.abs_path)
        if payload is None:
            continue
        if f.rel.endswith("profile.json") and isinstance(payload, dict):
            await _upsert_memory(
                session,
                key="profile",
                value=json.dumps(payload, ensure_ascii=False),
                source="seed.profile",
            )
            # flatten a few high-value fields for easy lookup
            for field in ("name", "display_name", "timezone", "organization", "title"):
                if payload.get(field) is not None:
                    await _upsert_memory(
                        session,
                        key=f"profile.{field}",
                        value=str(payload[field]),
                        source="seed.profile",
                    )
                    count += 1
            count += 1
        elif f.rel.endswith("personas.json"):
            await _upsert_memory(
                session,
                key="personas",
                value=json.dumps(payload, ensure_ascii=False),
                source="seed.profile",
            )
            count += 1
    return count


async def load_feedback_memory(session: AsyncSession, files: list[SeedFile]) -> int:
    count = 0
    for f in files:
        if f.route != "db.memory_feedback" or f.bytes == 0:
            continue
        payload = _read_json(f.abs_path)
        rows = _as_list(payload)
        for row in rows:
            fid = str(row.get("id") or f"f{count+1}")
            await _upsert_memory(
                session,
                key=f"feedback:{fid}",
                value=json.dumps(row, ensure_ascii=False),
                source="seed.feedback",
                confidence=1.0 if row.get("rating") == "up" else 0.4,
            )
            count += 1
    return count


async def load_all(
    session: AsyncSession,
    seed_root: Path,
    *,
    reset: bool = True,
    mirror: bool = True,
) -> dict[str, Any]:
    """
    Seed every file under seed_root:
    - known structured JSON → Postgres tables / memory_items
    - every non-empty file → DATA_DIR/seed/<relative path>
    - write seed_manifest.json
    """
    root = seed_root.resolve()
    files = discover_seed_files(root)
    if reset:
        await clear_structured(session)

    db_stats: dict[str, int] = {
        "notes": await load_notes(session, root),
        "tasks": await load_tasks(session, root),
        "calendar_events": await load_calendar(session, root),
        "conversations": await load_conversations(session, root),
        "memory_profile": await load_profile_memory(session, files),
        "memory_feedback": await load_feedback_memory(session, files),
    }

    mirror_stats: dict[str, Any] = {"copied": 0, "skipped_empty": [], "mirror_root": None}
    if mirror:
        layout = get_path_layout()
        mirror_stats = mirror_all(files, layout)
        manifest = write_manifest(
            seed_root=root,
            files=files,
            db_stats=db_stats,
            mirror_stats=mirror_stats,
            layout=layout,
        )
        mirror_stats["manifest"] = str(manifest)

    return {
        "file_count": len(files),
        "by_route": summarize(files)["by_route"],
        "db": db_stats,
        "mirror": mirror_stats,
    }
