"""Offline fakes for M7 tests: scripted LLM, in-memory run rows, in-memory meeting store."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any, Callable

from app.agents.meetings import Action, fingerprint
from app.db.models import AgentRun, AgentRunEvent
from app.llm.types import ChatMessage, LLMResult


class Seq(list):
    """Replies handed out one per call (the last one repeats)."""


class ScriptGateway:
    """Answers by `purpose`. A handler is a string, JSON-able data, a Seq (one reply per call, last repeats),
    or a callable(messages) -> str; an Exception instance (or a callable raising) simulates failures."""

    def __init__(self, handlers: dict[str, Any]) -> None:
        self.handlers = handlers
        self.calls: dict[str, int] = defaultdict(int)

    async def complete(
        self, messages: list[ChatMessage], *, model: str | None = None, purpose: str = "chat", max_tokens: int = 1024
    ) -> LLMResult:
        self.calls[purpose] += 1
        handler = self.handlers.get(purpose, "ok")
        if isinstance(handler, Seq):
            handler = handler.pop(0) if len(handler) > 1 else handler[0]
        if callable(handler):
            handler = handler(messages)
        if isinstance(handler, BaseException):
            raise handler
        text = handler if isinstance(handler, str) else json.dumps(handler)
        return LLMResult(text=text, model_id="fake", input_tokens=10, output_tokens=10, cost_usd=0.001)


class MemRunRepo:
    def __init__(self) -> None:
        self.runs: dict[str, AgentRun] = {}
        self.event_rows: dict[str, list[AgentRunEvent]] = defaultdict(list)
        self.queued: list[str] = []

    async def get(self, run_id: str) -> AgentRun | None:
        return self.runs.get(run_id)

    async def list(self, kind: str | None, limit: int) -> list[AgentRun]:
        return [r for r in self.runs.values() if kind in (None, r.kind)][:limit]

    async def find_start(self, kind: str, key: str) -> AgentRun | None:
        for r in self.runs.values():
            if r.kind == kind and r.idempotency_key == key and r.origin == "start":
                return r
        return None

    async def add(self, run: AgentRun) -> None:
        self.runs[run.id] = run

    async def commit(self) -> None:
        return None

    async def refresh_cancel(self, run: AgentRun) -> None:
        return None

    async def last_seq(self, run_id: str) -> int:
        rows = self.event_rows[run_id]
        return rows[-1].seq if rows else 0

    async def add_event(self, run_id: str, seq: int, event: str, payload: dict[str, Any]) -> None:
        self.event_rows[run_id].append(AgentRunEvent(run_id=run_id, seq=seq, event=event, payload=payload))

    async def events(self, run_id: str, after_seq: int) -> list[AgentRunEvent]:
        return [e for e in self.event_rows[run_id] if e.seq > after_seq]

    async def enqueue(self, run: AgentRun) -> None:
        self.queued.append(run.id)


class MemMeetingStore:
    """Same behaviour as DbMeetingStore, in dicts (one 'task' per commitment, never two)."""

    def __init__(self) -> None:
        self.meetings: dict[str, dict[str, Any]] = {}
        self.commitments: dict[str, dict[str, Any]] = {}
        self.tasks: dict[str, dict[str, Any]] = {}

    async def save_meeting(self, rec: dict[str, Any]) -> tuple[str, bool]:
        for mid, m in self.meetings.items():
            if m["transcript_sha"] == rec["transcript_sha"]:
                return mid, False
        mid = f"m{len(self.meetings) + 1}"
        self.meetings[mid] = {**rec, "id": mid}
        return mid, True

    async def open_commitments(self) -> list[dict[str, Any]]:
        return [dict(c) for c in self.commitments.values() if c["status"] == "open"]

    async def all_commitments(self) -> list[dict[str, Any]]:
        return [dict(c) for c in self.commitments.values()]

    async def recent_meetings(self, series_key: str, limit: int) -> list[dict[str, Any]]:
        rows = [m for m in self.meetings.values() if not series_key or m["series_key"] == series_key]
        rows.sort(key=lambda m: m.get("held_on") or "")
        return rows[-limit:]

    async def apply_actions(self, meeting_id: str, series_key: str, actions: list[Action]) -> list[dict[str, Any]]:
        out = []
        for a in actions:
            item = a.item
            base = {"action": a.kind, "owner": item["owner"], "text": item["text"], "due": item["due"],
                    "speaker": item["speaker"], "quote": item["quote"], "needs_clarification": item["vague"]}
            if a.kind == "unmatched_completion":
                out.append(base)
                continue
            if a.kind == "created":
                fp = fingerprint(item["owner"], item["text"])
                found = next((c for c in self.commitments.values() if c["fingerprint"] == fp), None)
                if found is None:
                    cid = f"c{len(self.commitments) + 1}"
                    tid = f"t{len(self.tasks) + 1}"
                    self.tasks[tid] = {"title": f"{item['owner']}: {item['text']}", "status": "open"}
                    found = {"id": cid, "fingerprint": fp, "owner": item["owner"], "text": item["text"], "due": item["due"],
                             "status": "open", "mentions": 1, "meeting_id": meeting_id, "task_id": tid,
                             "history": [{"meeting_id": meeting_id, "event": "opened"}]}
                    self.commitments[cid] = found
                else:
                    base["action"] = "unchanged"
                out.append({**base, "commitment_id": found["id"], "task_id": found["task_id"]})
                continue
            c = self.commitments[a.matched["id"]]  # type: ignore[index]
            if any(h["meeting_id"] == meeting_id for h in c["history"]):
                out.append({**base, "action": "unchanged", "commitment_id": c["id"], "task_id": c["task_id"]})
                continue
            if a.kind == "restated":
                c["mentions"] += 1
            elif a.kind == "reassigned":
                c["owner"] = item["owner"]
            elif a.kind == "closed":
                c["status"] = "closed"
                self.tasks[c["task_id"]]["status"] = "done"
            c["history"].append({"meeting_id": meeting_id, "event": a.kind})
            out.append({**base, "commitment_id": c["id"], "task_id": c["task_id"], "owner": c["owner"]})
        return out

class MemMemoryStore:
    def __init__(self) -> None:
        self.facts: dict[str, dict[str, Any]] = {}
        self.blocked: set[str] = set()

    async def list_facts(self, statuses):
        return [dict(f) for f in self.facts.values() if not statuses or f["status"] in statuses]

    async def get(self, fact_id):
        return dict(self.facts[fact_id]) if fact_id in self.facts else None

    async def save(self, fact):
        self.facts[fact["id"]] = dict(fact)

    async def delete(self, fact_id):
        self.facts.pop(fact_id, None)

    async def is_blocked(self, fingerprint):
        return fingerprint in self.blocked

    async def block(self, fingerprint):
        self.blocked.add(fingerprint)

    async def commit(self):
        return None
