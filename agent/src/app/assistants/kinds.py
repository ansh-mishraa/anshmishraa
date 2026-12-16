from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from app.assistants.base import BaseAssistant, ToolFn
from app.assistants.agents import EmailAssistant, MeetingAssistant, MemoryAssistant, PresentationAssistant
from app.assistants.knowledge import DocumentQAAssistant, ResearchAssistant, TabularAssistant
from app.db.models import MemoryItem
from app.errors import ValidationAppError
from app.schemas.calendar_event import CalendarEventCreate
from app.schemas.note import NoteCreate
from app.schemas.task import TaskCreate, TaskUpdate
from app.services.notes import NoteService
from app.services.calendar import CalendarService
from app.services.tasks import TaskService


class ChatbotAssistant(BaseAssistant):
    kind = "chatbot"
    purpose = "assistant.chatbot"
    description = "General conversation, greetings, explanations, brainstorming; anything no other assistant owns."


class PersonalisedAssistant(BaseAssistant):
    """Uses profile/preferences (seed `profile/*`, stored in memory_items) to shape replies."""

    kind = "personalised"
    purpose = "assistant.personalised"
    description = "Replies shaped by the user's own profile, preferences, tone and style."

    def __init__(self, *args: Any, persona_id: str | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.persona_id = persona_id

    async def _memory(self, key: str) -> Any | None:
        row = await self.session.scalar(select(MemoryItem).where(MemoryItem.key == key))
        if row is None:
            return None
        try:
            return json.loads(row.value)
        except json.JSONDecodeError:
            return row.value

    async def system_prompt(self) -> str:
        parts = ["You are a personal assistant. Tailor replies to the user's profile and style."]
        profile = await self._memory("profile")
        if isinstance(profile, dict):
            style = profile.get("communication_style") or {}
            parts.append(
                f"User: {profile.get('display_name') or profile.get('name', 'the user')}, "
                f"{profile.get('title', '')} at {profile.get('organization', '')}. "
                f"Timezone {profile.get('timezone', 'UTC')}; locale {profile.get('language', 'en')}. "
                f"Tone: {style.get('tone', 'neutral')}, verbosity: {style.get('verbosity', 'concise')}."
            )
            formats = profile.get("locale_formats") or {}
            if formats:
                parts.append(
                    f"Use date format {formats.get('date', 'ISO')}, {formats.get('time', '24h')} time, "
                    f"currency {formats.get('currency', '')}, numbers like {formats.get('example_number', '')}."
                )
        personas = await self._memory("personas")
        if isinstance(personas, dict) and self.persona_id:
            for p in [*personas.get("presets", []), *personas.get("custom", [])]:
                if p.get("id") == self.persona_id:
                    parts.append(p.get("system_prompt", ""))
        return " ".join(x for x in parts if x)


class CalendarAssistant(BaseAssistant):
    """Calendar only: touches data exclusively through CalendarService."""

    kind = "calendar"
    purpose = "assistant.calendar"
    description = "Meetings and events: what is on my calendar, schedule or create an event."

    async def system_prompt(self) -> str:
        now = datetime.now(timezone.utc).isoformat()
        return (
            "You manage the user's calendar. Current UTC time: "
            f"{now}. To act, reply with ONE line: "
            'ACTION {"tool": "list_events", "args": {"days": 7}} or '
            'ACTION {"tool": "create_event", "args": {"title": "...", "starts_at": "ISO", '
            '"ends_at": "ISO", "timezone": "Asia/Kolkata"}}. Otherwise answer briefly.'
        )

    def tools(self) -> dict[str, ToolFn]:
        svc = CalendarService(self.session)

        async def list_events(args: dict[str, Any]) -> str:
            days = int(args.get("days", 7))
            start = datetime.now(timezone.utc)
            rows = await svc.list_between(start, start + timedelta(days=max(1, min(days, 90))))
            if not rows:
                return "No events in that window."
            return "Events: " + "; ".join(f"{r.get('title')} @ {r.get('starts_at')}" for r in rows[:20])

        async def create_event(args: dict[str, Any]) -> str:
            try:
                data = CalendarEventCreate(**args)
            except Exception as exc:  # noqa: BLE001
                raise ValidationAppError(f"Invalid event arguments: {exc}") from exc
            created = await svc.create(data)
            return f"Created event '{created.title}' ({created.id})."

        return {"list_events": list_events, "create_event": create_event}


class TaskAssistant(BaseAssistant):
    """Tasks only: touches data exclusively through TaskService."""

    kind = "tasks"
    purpose = "assistant.tasks"
    description = "To-dos: add, find or complete a task; what do I need to do."

    async def system_prompt(self) -> str:
        return (
            "You manage the user's tasks. To act, reply with ONE line: "
            'ACTION {"tool": "search_tasks", "args": {"query": "..."}} or '
            'ACTION {"tool": "create_task", "args": {"title": "...", "description": "", "project_key": null}} or '
            'ACTION {"tool": "complete_task", "args": {"task_id": "...", "expected_version": 1}}. '
            "Otherwise answer briefly."
        )

    def tools(self) -> dict[str, ToolFn]:
        svc = TaskService(self.session)

        async def search_tasks(args: dict[str, Any]) -> str:
            rows = await svc.search(str(args.get("query", "")))
            if not rows:
                return "No matching tasks."
            return "Tasks: " + "; ".join(f"{t.title} [{t.status}] ({t.id})" for t in rows[:20])

        async def create_task(args: dict[str, Any]) -> str:
            try:
                data = TaskCreate(**args)
            except Exception as exc:  # noqa: BLE001
                raise ValidationAppError(f"Invalid task arguments: {exc}") from exc
            created = await svc.create(data)
            return f"Created task '{created.title}' ({created.id})."

        async def complete_task(args: dict[str, Any]) -> str:
            updated = await svc.update(
                str(args["task_id"]),
                TaskUpdate(expected_version=int(args["expected_version"]), status="done"),
            )
            return f"Marked '{updated.title}' done."

        return {
            "search_tasks": search_tasks,
            "create_task": create_task,
            "complete_task": complete_task,
        }


class NotesAssistant(BaseAssistant):
    """Notes only: touches data exclusively through NoteService."""

    kind = "notes"
    purpose = "assistant.notes"
    description = "The user's own notes: save a note, find or read what I wrote down."

    async def system_prompt(self) -> str:
        return (
            "You manage the user's notes. To act, reply with ONE line: "
            'ACTION {"tool": "search_notes", "args": {"query": "..."}} or '
            'ACTION {"tool": "create_note", "args": {"title": "...", "body": "..."}}. '
            "Otherwise answer briefly."
        )

    def tools(self) -> dict[str, ToolFn]:
        svc = NoteService(self.session)

        async def search_notes(args: dict[str, Any]) -> str:
            rows = await svc.search(str(args.get("query", "")))
            if not rows:
                return "No matching notes."
            return "Notes: " + "; ".join(f"{n.title or '(untitled)'}: {n.body[:120]} ({n.id})" for n in rows[:10])

        async def create_note(args: dict[str, Any]) -> str:
            try:
                data = NoteCreate(**args)
            except Exception as exc:  # noqa: BLE001
                raise ValidationAppError(f"Invalid note arguments: {exc}") from exc
            created = await svc.create(data)
            return f"Saved note '{created.title or '(untitled)'}' ({created.id})."

        return {"search_notes": search_notes, "create_note": create_note}


ASSISTANTS: dict[str, type[BaseAssistant]] = {
    "chatbot": ChatbotAssistant,
    "personalised": PersonalisedAssistant,
    "calendar": CalendarAssistant,
    "tasks": TaskAssistant,
    "notes": NotesAssistant,
    "documents": DocumentQAAssistant,
    "research": ResearchAssistant,
    "tabular": TabularAssistant,
    "meetings": MeetingAssistant,
    "presentations": PresentationAssistant,
    "email": EmailAssistant,
    "memory": MemoryAssistant,
}
