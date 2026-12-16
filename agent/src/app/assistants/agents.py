"""Chat front doors for the M7 agents. They add no logic of their own: each one turns a chat
message into the agent's input, runs it through the same durable `RunManager` the API uses, and
turns the result back into a readable reply. So `/v1/chat` and `/v1/agents/...` always agree.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.agents.common import AgentLLM
from app.agents.meetings import parse_turns
from app.assistants.base import AssistantReply, BaseAssistant
from app.db.models import AgentRun
from app.errors import AppError, NotFoundError, ValidationAppError
from app.services.runs import RunManager

_FILE_NAME = re.compile(r"([\w][\w .\-]*\.(?:txt|md|vtt|srt))", re.I)
_TEMPLATES = ("minimal", "corporate", "talk")


def failure_text(run: AgentRun) -> str:
    if run.status == "interrupted":
        return (
            f"That hit a temporary problem ({run.error}). Nothing was lost: finished steps are saved. "
            f"Resume it with POST /v1/agents/runs/{run.id}/resume."
        )
    return f"I could not finish that: {run.error}"


def format_meeting(r: dict[str, Any]) -> str:
    lines = [f"**{r.get('title') or 'Meeting'}**" + (f" ({r['held_on']})" if r.get("held_on") else "")]
    if r.get("participants"):
        lines.append("Participants: " + ", ".join(r["participants"]))
    if r.get("summary"):
        lines += ["", r["summary"]]
    if r.get("decisions"):
        lines += ["", "Decisions:"] + [f"- {d['decision']} ({d.get('speaker', '?')})" for d in r["decisions"]]
    if r.get("commitments"):
        lines += ["", "Commitments:"]
        for c in r["commitments"]:
            due = f", due {c['due']}" if c.get("due") else ", no date given"
            note = " - needs a clearer owner/date" if c.get("needs_clarification") else ""
            lines.append(f"- [{c['action']}] {c['owner']}: {c['text']}{due}{note}")
    if r.get("blockers"):
        lines += ["", "Blockers: " + "; ".join(r["blockers"])]
    t = r.get("trends") or {}
    if t.get("meetings_analysed", 0) > 1:
        lines += ["", f"Across {t['meetings_analysed']} meetings in this series:"]
        if t.get("recurring_topics"):
            lines.append("- recurring topics: " + ", ".join(f"{x['topic']} ({x['meetings']}x)" for x in t["recurring_topics"]))
        if t.get("slipping"):
            lines.append("- slipping: " + "; ".join(f"{x['owner']}: {x['text']} (raised {x['mentions']}x)" for x in t["slipping"]))
        if t.get("overdue"):
            lines.append("- overdue: " + "; ".join(f"{x['owner']}: {x['text']} (due {x['due']})" for x in t["overdue"]))
        c = t.get("commitments") or {}
        if c.get("close_rate") is not None:
            lines.append(f"- {c['closed']} of {c['open'] + c['closed']} commitments closed ({c['close_rate']:.0%})")
    for w in r.get("warnings", []):
        lines.append(f"Note: {w}")
    for f in r.get("failed_parts", []):
        lines.append(f"Note: the '{f['branch']}' part failed ({f['error']}); the rest is complete.")
    return "\n".join(lines)


class _AgentAssistant(BaseAssistant):
    run_kind = ""

    def _input(self, text: str) -> dict[str, Any]:  # pragma: no cover - overridden
        raise NotImplementedError

    def _format(self, run: AgentRun) -> str:  # pragma: no cover - overridden
        raise NotImplementedError

    async def chat(self, text: str, *, conversation_id: str | None = None) -> AssistantReply:
        conv_id, _ = await self._open_turn(text, conversation_id)
        try:
            data = self._input(text)
            run, reused = await RunManager(self.session, self.gateway).start(self.run_kind, data)
        except (ValidationAppError, NotFoundError) as exc:
            reply, run = str(exc), None
        else:
            reply = self._format(run) if run.status in {"succeeded", "partial"} else failure_text(run)
            if reused:
                reply = "(I analysed this exact input before, so this is the saved result.)\n\n" + reply
        await self._close_turn(conv_id, reply)
        return AssistantReply(conv_id, reply, "agent", float(run.cost_usd) if run else 0.0, run_id=run.id if run else None)


class MeetingAssistant(_AgentAssistant):
    kind = "meetings"
    purpose = "assistant.meetings"
    run_kind = "meeting"
    description = (
        "Meeting transcripts: paste a transcript or name a transcript file to get the summary, decisions, "
        "who promised what (turned into tasks), and trends across meetings; ask what is still open."
    )

    def _input(self, text: str) -> dict[str, Any]:
        turns, _ = parse_turns(text)
        if len(turns) >= 3:
            return {"transcript": text}
        found = _FILE_NAME.search(text)
        if found:
            return {"source": found.group(1).strip()}
        raise ValidationAppError(
            "Paste the transcript (lines like 'Name: what they said') or give the transcript file name."
        )

    def _format(self, run: AgentRun) -> str:
        return format_meeting(run.result or {})

    async def chat(self, text: str, *, conversation_id: str | None = None) -> AssistantReply:
        turns, _ = parse_turns(text)
        if len(turns) < 3 and not _FILE_NAME.search(text):
            return await self._open_items(text, conversation_id)
        return await super().chat(text, conversation_id=conversation_id)

    async def _open_items(self, text: str, conversation_id: str | None) -> AssistantReply:
        """No transcript in the message: answer from what earlier meetings left open."""
        from app.agents.meetings import compute_trends
        from app.agents.stores import DbMeetingStore

        conv_id, _ = await self._open_turn(text, conversation_id)
        store = DbMeetingStore(self.session)
        commitments = await store.all_commitments()
        if not commitments:
            reply = "No meetings analysed yet. Paste a transcript or give a transcript file name and I will analyse it."
        else:
            t = compute_trends(await store.recent_meetings("", 12), commitments, None)
            opens = [c for c in commitments if c["status"] == "open"]
            lines = [f"{len(opens)} open commitment(s):"] + [
                f"- {c['owner']}: {c['text']}" + (f" (due {c['due']})" if c.get("due") else "") for c in opens[:20]
            ]
            if t["slipping"]:
                lines += ["", "Slipping: " + "; ".join(f"{x['owner']}: {x['text']}" for x in t["slipping"])]
            reply = "\n".join(lines)
        await self._close_turn(conv_id, reply)
        return AssistantReply(conv_id, reply, "none", 0.0)


class PresentationAssistant(_AgentAssistant):
    kind = "presentations"
    purpose = "assistant.presentations"
    run_kind = "presentation"
    description = "Create a presentation (self-contained HTML slides in the brand style, with charts) from a topic or a document."

    def _input(self, text: str) -> dict[str, Any]:
        data: dict[str, Any] = {"topic": text.strip()}
        for name in _TEMPLATES:
            if re.search(rf"\b{name}\b", text, re.I):
                data["template"] = name
        count = re.search(r"\b(\d{1,2})[- ]slides?\b", text, re.I)
        if count:
            data["slide_count"] = int(count.group(1))
        return data

    def _format(self, run: AgentRun) -> str:
        r, art = run.result or {}, (run.result or {}).get("artifact") or {}
        lines = [f"Created the presentation **{r.get('title')}** ({art.get('slides')} slides, template {art.get('template')})."]
        lines += [f"{i}. {t}" for i, t in enumerate(r.get("slide_titles", []), 1)]
        if art.get("path"):
            lines.append(f"\nOpen it: /v1/agents/presentations/{run.id}/html (file: {Path(art['path']).name})")
        lines += [f"Note: {w}" for w in r.get("warnings", [])]
        return "\n".join(lines)


class EmailAssistant(_AgentAssistant):
    kind = "email"
    purpose = "assistant.email"
    run_kind = "email"
    description = "Summarise an email and prepare a reply draft for the user to review. It never sends anything."

    def _input(self, text: str) -> dict[str, Any]:
        head, sep, tail = text.partition("\n---")
        if sep and tail.strip():
            return {"instructions": head.strip(), "message": tail.lstrip("-\n ").strip()}
        return {"message": text}

    def _format(self, run: AgentRun) -> str:
        r = run.result or {}
        lines = [r.get("summary", "")]
        if r.get("asks"):
            lines += ["Asks: " + "; ".join(map(str, r["asks"]))]
        if r.get("deadlines"):
            lines += ["Deadlines: " + "; ".join(map(str, r["deadlines"]))]
        if r.get("needs_my_decision"):
            lines += ["Needs your decision: " + "; ".join(map(str, r["needs_my_decision"]))]
        for f in r.get("flags", []):
            lines.append(f"Warning ({f['type']}): {f['detail']} {f.get('snippet', '')}".strip())
        lines += ["", "Draft reply:", r.get("draft", ""), "", r.get("note", "")]
        lines += [f"Note: {w}" for w in r.get("warnings", [])]
        return "\n".join(lines)


class MemoryAssistant(BaseAssistant):
    """'Remember ...', 'what do you remember about me', 'forget ...', 'why do you think that'."""

    kind = "memory"
    purpose = "assistant.memory"
    description = (
        "What the assistant remembers about the user: remember a preference, list memories, forget something, "
        "or explain why it believes something."
    )

    async def chat(self, text: str, *, conversation_id: str | None = None) -> AssistantReply:
        conv_id, _ = await self._open_turn(text, conversation_id)
        cost = 0.0
        try:
            reply, cost = await self._handle(text, conv_id)
        except AppError as exc:
            reply = str(exc)
        await self._close_turn(conv_id, reply)
        return AssistantReply(conv_id, reply, "agent" if cost else "none", cost)

    async def _handle(self, text: str, conv_id: str) -> tuple[str, float]:
        svc = self.memory()
        low = text.lower()
        if re.search(r"\b(forget|delete|erase|remove)\b", low):
            target = re.sub(r"(?i)\b(please|forget|delete|erase|remove|about|that|my|the)\b", " ", text)
            if re.search(r"(?i)\beverything\b|\ball (?:of )?(?:it|memories)\b", text):
                out = await svc.forget_all()
                return f"Forgot all {out['forgotten']} memories.", 0.0
            hits = await svc.relevant(target, limit=1)
            if not hits:
                return "I could not find a memory matching that. Ask 'what do you remember about me' to see them.", 0.0
            await svc.forget(hits[0]["id"])
            return f"Forgot: {hits[0]['statement']} I will not learn it again unless you tell me to.", 0.0
        if re.search(r"\bwhy\b.*\b(think|believe|know|say)\b", low):
            hits = await svc.relevant(text, limit=1)
            if not hits:
                return "I do not have a memory matching that, so I am not claiming it.", 0.0
            return (await svc.why(hits[0]["id"]))["explanation"], 0.0
        if re.search(r"\b(remember|keep in mind|note that|from now on)\b", low):
            llm = AgentLLM(self.gateway)
            out = await svc.learn_from_text(llm, text, source={"type": "chat", "ref": f"conversation {conv_id}"}, explicit=True)
            saved = [o for o in out if o["outcome"] in {"created", "merged", "replaced", "conflict"}]
            if not saved:
                why = next((o.get("reason") for o in out if o.get("reason")), "I did not find a lasting fact in that.")
                return f"Nothing saved. {why}", llm.cost_usd
            lines = []
            for o in saved:
                tag = {"conflict": "CONFLICT - kept both, ask me to resolve", "replaced": "updated", "merged": "already knew, strengthened"}.get(o["outcome"], "saved")
                lines.append(f"- {o['fact']['statement']} ({tag})")
            return "Remembered:\n" + "\n".join(lines), llm.cost_usd
        facts = [f for f in await svc.list() if f["status"] in {"active", "conflict"}]
        if not facts:
            return "I do not remember anything about you yet. Tell me 'remember that ...'.", 0.0
        lines = [f"- {f['statement']} ({f['confidence']:.0%}{', pinned' if f['pinned'] else ''}{', CONFLICT' if f['status'] == 'conflict' else ''}) [{f['id']}]" for f in facts]
        return "What I remember:\n" + "\n".join(lines), 0.0
