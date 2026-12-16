"""Meeting notes analyzer: transcript -> summary, decisions, commitments, trends, follow-up tasks.

Graph:  parse -> [summarize | find_decisions | find_commitments | find_topics] (parallel)
              -> join -> verify <-> revise (self-check, capped) -> persist -> trends

Rules that matter:
  * every decision/commitment must be backed by a quote that really is in the transcript, and the
    speaker is taken from the turn that quote appears in (never trusted from the model);
  * commitments live across meetings: a later "done" closes them, a restatement is counted, an
    owner change reassigns them;
  * running the same transcript again creates nothing new (meeting hash, commitment matching,
    one task per commitment).
"""

from __future__ import annotations

import hashlib
import operator
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from app.agents.common import Deps, run_branch, step_retry_policy, wrap_untrusted
from app.agents.spec import GraphSpec
from app.errors import NotFoundError, ValidationAppError
from app.settings import get_settings

MAX_TRANSCRIPT_CHARS = 200_000
_HEADER_WORDS = {
    "date", "time", "attendees", "agenda", "title", "meeting", "location", "notes", "topic",
    "subject", "present", "absent", "participants", "note", "summary", "action", "actions",
}
_TURN = re.compile(r"^\s*(?:\[?\d{1,2}:\d{2}(?::\d{2})?\]?\s*)?([A-Z][\w.'-]*(?: [A-Z][\w.'-]*){0,3})\s*:\s*(.+)$")
_STOP = frozenset(
    "a an the and or of to in on at for by with from is are was were be been i we you he she they it "
    "this that will would can could should shall may might do does did have has had so then also "
    "just going gonna ll re ve my our your their its me us them".split()
)


# -- pure helpers ---------------------------------------------------------------


@dataclass
class Turn:
    idx: int
    speaker: str
    text: str

    def as_dict(self) -> dict[str, Any]:
        return {"idx": self.idx, "speaker": self.speaker, "text": self.text}


def parse_turns(transcript: str) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Split 'Name: words' lines into turns. Returns (turns, header fields like title/date)."""
    turns: list[Turn] = []
    headers: dict[str, str] = {}
    for raw in transcript.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = _TURN.match(line)
        if m and m.group(1).lower() not in _HEADER_WORDS:
            turns.append(Turn(len(turns), m.group(1).strip(), m.group(2).strip()))
        elif m and m.group(1).lower() in _HEADER_WORDS:
            headers[m.group(1).lower()] = m.group(2).strip()
        elif turns:
            turns[-1].text += " " + line  # wrapped line: belongs to the current speaker
        elif line.startswith("#"):
            headers.setdefault("title", line.lstrip("# ").strip())
    return [t.as_dict() for t in turns], headers


def tokens(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP and len(w) > 1]


def jaccard(a: str, b: str) -> float:
    sa, sb = set(tokens(a)), set(tokens(b))
    return len(sa & sb) / len(sa | sb) if sa and sb else 0.0


def fingerprint(owner: str, text: str) -> str:
    key = f"{owner.strip().lower()}|{' '.join(sorted(set(tokens(text)))[:10])}"
    return hashlib.sha256(key.encode()).hexdigest()[:32]


def derive_series_and_date(name: str) -> tuple[str, str | None]:
    """'mt04-beacon-weekly-sync-2026-03-06.txt' -> ('beacon weekly sync', '2026-03-06')."""
    stem = Path(name).stem if "." in name[-6:] else name
    found = re.search(r"(20\d{2}-\d{2}-\d{2})", stem)
    held = found.group(1) if found else None
    series = re.sub(r"(20\d{2}-\d{2}-\d{2})", " ", stem)
    series = re.sub(r"^mt\d+[-_ ]*", "", series, flags=re.I)
    series = re.sub(r"\b(meeting|notes|transcript|minutes)\b", " ", series, flags=re.I)
    series = re.sub(r"[^a-zA-Z]+", " ", series).strip().lower()
    return series, held


def quote_turn(quote: str, turns: list[dict[str, Any]], threshold: float = 0.8) -> dict[str, Any] | None:
    """The turn that contains (most of) `quote`, or None if the quote is not in the transcript."""
    qt = set(tokens(quote))
    if not qt:
        return None
    best, best_score = None, 0.0
    for t in turns:
        score = len(qt & set(tokens(t["text"]))) / len(qt)
        if score > best_score:
            best, best_score = t, score
    return best if best_score >= threshold else None


def check_items(
    items: list[dict[str, Any]], turns: list[dict[str, Any]], *, drop_ungrounded: bool
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Ground items in the transcript. Returns (kept_items, issues)."""
    kept: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    for item in items:
        turn = quote_turn(str(item.get("quote", "")), turns)
        if turn is None:
            if drop_ungrounded:
                continue
            kept.append(item)
            issues.append({"item": item, "index": len(kept) - 1, "problem": "quote not found in the transcript"})
            continue
        fixed = dict(item)
        if fixed.get("speaker") != turn["speaker"]:
            fixed["speaker_corrected"] = fixed.get("speaker")
            fixed["speaker"] = turn["speaker"]  # who actually said it
        kept.append(fixed)
    return kept, issues


def normalise_commitment(item: dict[str, Any], held_on: str | None) -> dict[str, Any] | None:
    text = str(item.get("text", "")).strip()
    if not text:
        return None
    speaker = str(item.get("speaker", "")).strip()
    owner = str(item.get("owner") or speaker).strip()  # "I'll sort that": the speaker owns it
    due = item.get("due")
    if due is not None and not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", str(due)):
        due = None
    kind = str(item.get("kind", "new")).lower()
    if kind not in {"new", "completed", "reassigned"}:
        kind = "new"
    return {
        "owner": owner, "text": text, "due": due, "quote": str(item.get("quote", "")),
        "speaker": speaker, "kind": kind, "reassigned_from": item.get("reassigned_from"),
        "vague": due is None,
    }


@dataclass
class Action:
    kind: str  # created | restated | closed | reassigned | unmatched_completion
    item: dict[str, Any]
    matched: dict[str, Any] | None = None


def best_match(item: dict[str, Any], open_items: list[dict[str, Any]], used: set[str]) -> dict[str, Any] | None:
    best, best_score = None, 0.0
    for c in open_items:
        if c["id"] in used:
            continue
        score = jaccard(item["text"], c["text"])
        owners = {item["owner"].lower(), str(item.get("reassigned_from") or "").lower()}
        if c["owner"].lower() in owners:
            score += 0.15
        if score > best_score:
            best, best_score = c, score
    return best if best_score >= 0.5 else None


def reconcile(items: list[dict[str, Any]], open_items: list[dict[str, Any]]) -> list[Action]:
    """Decide what each extracted commitment means given the promises still open."""
    used: set[str] = set()
    actions: list[Action] = []
    for item in items:
        match = best_match(item, open_items, used)
        if item["kind"] == "completed":
            if match:
                used.add(match["id"])
                actions.append(Action("closed", item, match))
            else:
                actions.append(Action("unmatched_completion", item))
        elif match:
            used.add(match["id"])
            kind = "reassigned" if item["kind"] == "reassigned" and match["owner"] != item["owner"] else "restated"
            actions.append(Action(kind, item, match))
        else:
            actions.append(Action("created", item))
    return actions


def compute_trends(meetings: list[dict[str, Any]], commitments: list[dict[str, Any]], today: str | None = None) -> dict[str, Any]:
    """What keeps coming back, what keeps slipping. `meetings` oldest first."""
    today = today or date.today().isoformat()
    counts: Counter[str] = Counter()
    for m in meetings:
        for topic in {t.strip().lower() for t in m.get("topics", []) if t.strip()}:
            counts[topic] += 1
    n = len(meetings)
    latest = {t.strip().lower() for t in (meetings[-1].get("topics", []) if meetings else [])}
    recurring = sorted(t for t, c in counts.items() if c >= 2)
    open_c = [c for c in commitments if c["status"] == "open"]
    closed = [c for c in commitments if c["status"] == "closed"]
    overdue = [c for c in open_c if c.get("due") and c["due"] < today]
    slipping = [c for c in open_c if c.get("mentions", 1) >= 2]
    by_owner = Counter(c["owner"] for c in open_c)
    return {
        "meetings_analysed": n,
        "recurring_topics": [{"topic": t, "meetings": counts[t]} for t in sorted(recurring, key=lambda x: -counts[x])],
        "new_topics": sorted(latest - {t for t, c in counts.items() if c >= 2} if n > 1 else []),
        "commitments": {
            "open": len(open_c), "closed": len(closed), "overdue": len(overdue),
            "close_rate": round(len(closed) / len(commitments), 2) if commitments else None,
            "no_due_date": len([c for c in open_c if not c.get("due")]),
        },
        "slipping": [{"id": c["id"], "owner": c["owner"], "text": c["text"], "mentions": c["mentions"]} for c in slipping],
        "overdue": [{"id": c["id"], "owner": c["owner"], "text": c["text"], "due": c["due"]} for c in overdue],
        "open_by_owner": dict(by_owner),
    }


# -- graph --------------------------------------------------------------------------


class MeetingState(TypedDict, total=False):
    transcript: str
    title: str
    source: str
    held_on: str | None
    series_key: str
    transcript_sha: str
    turns: list[dict[str, Any]]
    participants: list[str]
    summary: str
    decisions: list[dict[str, Any]]
    commitments: list[dict[str, Any]]
    topics: list[str]
    blockers: list[str]
    branch_errors: Annotated[list[dict[str, Any]], operator.add]
    issues: list[dict[str, Any]]
    revisions: int
    warnings: list[str]
    meeting_id: str
    actions: list[dict[str, Any]]
    trends: dict[str, Any]


def _transcript_block(state: MeetingState) -> str:
    return wrap_untrusted(state["transcript"][:60_000])


def build_meeting_graph(deps: Deps) -> StateGraph:
    retry = step_retry_policy(deps.settings)
    max_rev = max(0, deps.settings.agent_max_revisions)

    async def parse(state: MeetingState) -> dict[str, Any]:
        turns, headers = parse_turns(state["transcript"])
        if not turns:
            raise ValidationAppError("No speaker turns found. Expected lines like 'Name: what they said'.")
        participants = sorted({t["speaker"] for t in turns})
        series, held = derive_series_and_date(state.get("source") or state.get("title") or "")
        held_on = state.get("held_on") or held or (headers.get("date", "")[:10] or None)
        if held_on and not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", held_on):
            held_on = None
        title = state.get("title") or headers.get("title") or headers.get("meeting") or series.title() or "Meeting"
        return {
            "turns": turns, "participants": participants, "title": title, "held_on": held_on,
            "series_key": series or re.sub(r"[^a-z]+", " ", title.lower()).strip(),
            "transcript_sha": hashlib.sha256(" ".join(state["transcript"].split()).encode()).hexdigest(),
            "revisions": 0, "warnings": [],
        }

    def fan_out(state: MeetingState) -> list[Send]:
        return [Send(n, state) for n in ("summarize", "find_decisions", "find_commitments", "find_topics")]

    async def summarize(state: MeetingState) -> dict[str, Any]:
        async def go() -> dict[str, Any]:
            text = await deps.llm.text(
                "Summarise this meeting in at most 120 words: purpose, main outcomes, open questions. "
                "Plain prose, no preamble.",
                _transcript_block(state), purpose="meeting.summary",
            )
            return {"summary": text}
        return await run_branch("summarize", go, required=False)

    async def find_decisions(state: MeetingState) -> dict[str, Any]:
        async def go() -> dict[str, Any]:
            data = await deps.llm.json(
                'List decisions that were actually made. JSON: [{"decision": "...", "speaker": "...", '
                '"quote": "exact words from the transcript"}]. Empty list if none.',
                _transcript_block(state), purpose="meeting.decisions",
            )
            return {"decisions": [d for d in data if isinstance(d, dict) and d.get("decision")]}
        return await run_branch("find_decisions", go, required=False)

    async def find_commitments(state: MeetingState) -> dict[str, Any]:
        async def go() -> dict[str, Any]:
            data = await deps.llm.json(
                "Find every commitment/promise, including vague ones ('I'll sort that', 'leave it with me') "
                "and ones whose owner changes mid-meeting (report the FINAL owner). Resolve due dates to "
                f"ISO dates relative to the meeting date {state.get('held_on') or 'unknown'}; use null if no "
                "date was said. JSON: [{\"owner\": \"who must do it\", \"text\": \"what\", \"due\": "
                "\"YYYY-MM-DD or null\", \"speaker\": \"who said it\", \"quote\": \"exact words\", "
                "\"kind\": \"new | completed | reassigned\", \"reassigned_from\": \"name or null\"}]. "
                "Use kind=completed when someone reports that an earlier promise is now done.",
                _transcript_block(state), purpose="meeting.commitments",
            )
            items = [normalise_commitment(d, state.get("held_on")) for d in data if isinstance(d, dict)]
            return {"commitments": [i for i in items if i]}
        return await run_branch("find_commitments", go, required=True)

    async def find_topics(state: MeetingState) -> dict[str, Any]:
        async def go() -> dict[str, Any]:
            data = await deps.llm.json(
                'Name the main topics (2-4 word labels, max 8) and any blockers. JSON: '
                '{"topics": ["..."], "blockers": ["..."]}',
                _transcript_block(state), purpose="meeting.topics",
            )
            return {"topics": [str(t) for t in data.get("topics", [])][:8], "blockers": [str(b) for b in data.get("blockers", [])][:8]}
        return await run_branch("find_topics", go, required=False)

    async def join(state: MeetingState) -> dict[str, Any]:
        await deps.emit("branches_joined", {"failed": [e["branch"] for e in state.get("branch_errors", [])]})
        return {}

    async def verify(state: MeetingState) -> dict[str, Any]:
        final = state.get("revisions", 0) >= max_rev
        turns = state["turns"]
        decisions, d_issues = check_items(state.get("decisions", []), turns, drop_ungrounded=final)
        commitments, c_issues = check_items(state.get("commitments", []), turns, drop_ungrounded=final)
        issues = [{"list": "decisions", **i} for i in d_issues] + [{"list": "commitments", **i} for i in c_issues]
        update: dict[str, Any] = {"decisions": decisions, "commitments": commitments, "issues": issues}
        if final:
            dropped = (len(state.get("decisions", [])) - len(decisions)) + (len(state.get("commitments", [])) - len(commitments))
            if dropped:
                update["warnings"] = [*state.get("warnings", []), f"{dropped} item(s) dropped: no supporting quote in the transcript"]
        return update

    def after_verify(state: MeetingState) -> str:
        return "revise" if state.get("issues") and state.get("revisions", 0) < max_rev else "persist"

    async def revise(state: MeetingState) -> dict[str, Any]:
        out: dict[str, Any] = {"revisions": state.get("revisions", 0) + 1}
        for name in ("decisions", "commitments"):
            flagged = [i for i in state["issues"] if i["list"] == name]
            if not flagged:
                continue
            fixed = await deps.llm.json(
                "These extracted items have a quote that is not in the transcript. For each, return the same "
                'item with a corrected EXACT quote from the transcript, or {"drop": true} if the transcript '
                "does not support it. Return a JSON list in the same order.",
                f"ITEMS: {[i['item'] for i in flagged]}\n{_transcript_block(state)}", purpose="meeting.revise",
            )
            fixed = fixed if isinstance(fixed, list) else []
            replaced = {i["index"]: new for i, new in zip(flagged, fixed)}
            merged: list[dict[str, Any]] = []
            for idx, item in enumerate(state[name]):
                new = replaced.get(idx, item)
                if not isinstance(new, dict):
                    new = item
                if new.get("drop"):
                    continue
                if name == "commitments" and idx in replaced:
                    new = normalise_commitment(new, state.get("held_on")) or item
                merged.append(new)
            out[name] = merged
        return out
    async def persist(state: MeetingState) -> dict[str, Any]:
        store = deps.store
        meeting_id, created = await store.save_meeting(
            {
                "transcript_sha": state["transcript_sha"], "title": state["title"], "series_key": state["series_key"],
                "held_on": state.get("held_on"), "source": state.get("source"), "participants": state["participants"],
                "summary": state.get("summary", ""), "decisions": state.get("decisions", []),
                "topics": state.get("topics", []), "transcript": state["transcript"],
            }
        )
        open_items = await store.open_commitments()
        actions = reconcile(state.get("commitments", []), open_items)
        applied = await store.apply_actions(meeting_id, state.get("series_key", ""), actions)
        await deps.commit()  # side effects are saved before the checkpoint says this step is done
        await deps.emit("persisted", {"meeting_id": meeting_id, "new_meeting": created})
        return {"meeting_id": meeting_id, "actions": applied}

    async def trends(state: MeetingState) -> dict[str, Any]:
        meetings = await deps.store.recent_meetings(state.get("series_key", ""), 12)
        commitments = await deps.store.all_commitments()
        return {"trends": compute_trends(meetings, commitments, state.get("held_on"))}

    g = StateGraph(MeetingState)
    g.add_node("parse", parse, retry_policy=retry)
    for name, fn in (("summarize", summarize), ("find_decisions", find_decisions),
                     ("find_commitments", find_commitments), ("find_topics", find_topics)):
        g.add_node(name, fn, retry_policy=retry)
    g.add_node("join", join)
    g.add_node("verify", verify)
    g.add_node("revise", revise, retry_policy=retry)
    g.add_node("persist", persist, retry_policy=retry)
    g.add_node("trends", trends, retry_policy=retry)
    g.add_edge(START, "parse")
    g.add_conditional_edges("parse", fan_out, ["summarize", "find_decisions", "find_commitments", "find_topics"])
    for name in ("summarize", "find_decisions", "find_commitments", "find_topics"):
        g.add_edge(name, "join")
    g.add_edge("join", "verify")
    g.add_conditional_edges("verify", after_verify, ["revise", "persist"])
    g.add_edge("revise", "verify")
    g.add_edge("persist", "trends")
    g.add_edge("trends", END)
    return g


# -- input / output ---------------------------------------------------------------


def seed_transcript_dir() -> Path:
    return Path(get_settings().data_dir) / "seed" / "meeting-transcripts"


def normalize_input(data: dict[str, Any]) -> dict[str, Any]:
    transcript = str(data.get("transcript") or "")
    source = str(data.get("source") or "")
    if not transcript and source:
        name = Path(source).name  # a bare file name only: never a path
        path = seed_transcript_dir() / name
        if name != source or not path.is_file():
            raise NotFoundError(f"Transcript not found in the seed transcripts folder: {source}")
        transcript = path.read_text(encoding="utf-8", errors="replace")
    transcript = transcript.replace("\r\n", "\n").strip()
    if len(transcript) < 20:
        raise ValidationAppError("Provide a transcript (or a seed transcript file name in `source`).")
    if len(transcript) > MAX_TRANSCRIPT_CHARS:
        raise ValidationAppError(f"Transcript too long (max {MAX_TRANSCRIPT_CHARS} characters).")
    out = {"transcript": transcript, "title": str(data.get("title") or ""), "source": source or str(data.get("title") or "")}
    if data.get("held_on"):
        out["held_on"] = str(data["held_on"])
    return out


def to_result(values: dict[str, Any]) -> dict[str, Any]:
    return {
        "meeting_id": values.get("meeting_id"), "title": values.get("title"), "held_on": values.get("held_on"),
        "participants": values.get("participants", []), "summary": values.get("summary", ""),
        "decisions": values.get("decisions", []), "topics": values.get("topics", []),
        "blockers": values.get("blockers", []), "commitments": values.get("actions", []),
        "trends": values.get("trends", {}), "warnings": values.get("warnings", []),
        "failed_parts": values.get("branch_errors", []),
    }


def make_store(session):
    from app.agents.stores import DbMeetingStore

    return DbMeetingStore(session)


SPEC = GraphSpec(
    kind="meeting",
    description="Analyse a meeting transcript: summary, decisions, commitments, follow-up tasks, trends.",
    build=build_meeting_graph,
    nodes=("parse", "summarize", "find_decisions", "find_commitments", "find_topics", "join", "verify", "persist", "trends"),
    normalize_input=normalize_input,
    to_result=to_result,
    make_store=make_store,
    # the same words are the same job, whichever title or file name they came with
    identity=lambda d: hashlib.sha256(" ".join(d["transcript"].split()).encode()).hexdigest(),
)
