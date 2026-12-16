"""M7 graphs and run machinery, fully offline: scripted LLM, in-memory rows/checkpoints/store."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.agents.checkpoint import DurableSaver, MemoryCheckpointStore
from app.agents.common import PermanentAgentError, TemporaryAgentError
from app.agents.meetings import (
    check_items,
    compute_trends,
    derive_series_and_date,
    fingerprint,
    parse_turns,
    reconcile,
)
from app.llm.types import ProviderError
from app.services.runs import RunManager, diff_results
from app.settings import get_settings_manager
from tests.m7_fakes import MemMeetingStore, MemRunRepo, ScriptGateway, Seq

TRANSCRIPT_1 = """Meeting: Beacon weekly sync
Date: 2026-03-06
Omar: Okay, let's start. Did the forecast refresh finish?
Priya: Not yet. I'll sort that by Friday.
Omar: Fine. Karan, can you send the Helio extract to Vikram?
Karan: Sure, I'll send it tomorrow.
Priya: Actually Karan is busy, I'll take the Helio extract instead.
Omar: Good. We decided to move the review to Thursday.
Karan: I'll sort that.
"""

TRANSCRIPT_2 = """Meeting: Beacon weekly sync
Date: 2026-03-13
Omar: Quick status please.
Priya: The forecast refresh is done and the numbers are posted.
Karan: The helio extract is still pending.
"""

COMMITMENTS_1 = [
    {"owner": "Priya", "text": "Finish the forecast refresh", "due": "2026-03-13", "speaker": "Omar",
     "quote": "I'll sort that by Friday", "kind": "new"},
    {"owner": "Priya", "text": "Send the Helio extract to Vikram", "due": None, "speaker": "Priya",
     "quote": "I'll take the Helio extract instead", "kind": "reassigned", "reassigned_from": "Karan"},
    {"owner": "Omar", "text": "Book the offsite venue", "due": None, "speaker": "Omar",
     "quote": "I will book the offsite venue", "kind": "new"},  # never said: must be dropped
]
DECISIONS_1 = [{"decision": "Move the review to Thursday", "speaker": "Omar",
                "quote": "We decided to move the review to Thursday"}]


def meeting_handlers(**over):
    h = {
        "meeting.summary": "Weekly sync on the forecast refresh and the Helio extract.",
        "meeting.decisions": DECISIONS_1,
        "meeting.commitments": COMMITMENTS_1,
        "meeting.topics": {"topics": ["forecast refresh", "helio extract"], "blockers": ["vendor data late"]},
        "meeting.revise": [{"drop": True}],
    }
    h.update(over)
    return h


@pytest.fixture(autouse=True)
def fast_retries():
    mgr = get_settings_manager()
    mgr._settings = mgr.settings.model_copy(update={"agent_retry_wait_ms": 0})


def make_manager(handlers, *, repo=None, ckpt=None, store=None):
    repo = repo or MemRunRepo()
    ckpt = ckpt or MemoryCheckpointStore()
    store = store or MemMeetingStore()
    gw = ScriptGateway(handlers)
    return RunManager(None, gw, repo=repo, checkpoint_store=ckpt, stores={"meeting": store}), gw, repo, ckpt, store


# -- pure helpers ----------------------------------------------------------------------------


def test_parse_turns_and_headers():
    turns, headers = parse_turns(TRANSCRIPT_1)
    assert headers["date"] == "2026-03-06"
    assert [t["speaker"] for t in turns][:3] == ["Omar", "Priya", "Omar"]
    assert "wrapped" not in turns[0]["text"]


def test_series_and_date_from_file_name():
    assert derive_series_and_date("mt04-beacon-weekly-sync-2026-03-06.txt") == ("beacon weekly sync", "2026-03-06")


def test_speaker_is_taken_from_the_quote_not_the_model():
    turns, _ = parse_turns(TRANSCRIPT_1)
    items, issues = check_items([COMMITMENTS_1[0]], turns, drop_ungrounded=False)
    assert items[0]["speaker"] == "Priya" and items[0]["speaker_corrected"] == "Omar" and not issues


def test_reconcile_matches_restated_and_completed():
    open_items = [{"id": "c1", "owner": "Priya", "text": "Finish the forecast refresh", "due": None}]
    restated = {"owner": "Priya", "text": "finish forecast refresh", "kind": "new", "due": None, "vague": True}
    done = {"owner": "Priya", "text": "forecast refresh done finished", "kind": "completed", "due": None, "vague": True}
    assert reconcile([restated], open_items)[0].kind == "restated"
    assert reconcile([done], open_items)[0].kind == "closed"
    assert reconcile([{**done, "text": "totally unrelated thing"}], open_items)[0].kind == "unmatched_completion"


def test_fingerprint_stable_for_word_order_and_case():
    assert fingerprint("Priya", "Send the extract") == fingerprint("priya", "extract send THE")


def test_trends_recurring_and_slipping():
    meetings = [{"topics": ["Forecast", "Pricing"]}, {"topics": ["forecast", "hiring"]}]
    commitments = [
        {"id": "a", "owner": "P", "text": "x", "status": "open", "due": "2026-01-01", "mentions": 3},
        {"id": "b", "owner": "K", "text": "y", "status": "closed", "due": None, "mentions": 1},
    ]
    t = compute_trends(meetings, commitments, today="2026-03-01")
    assert t["recurring_topics"] == [{"topic": "forecast", "meetings": 2}]
    assert t["commitments"]["overdue"] == 1 and t["slipping"][0]["id"] == "a"


# -- meeting graph through the run manager --------------------------------------------------------


async def test_meeting_run_creates_grounded_commitments_and_tasks_once():
    mgr, gw, repo, _, store = make_manager(meeting_handlers())
    run, reused = await mgr.start("meeting", {"transcript": TRANSCRIPT_1, "source": "mt04-beacon-weekly-sync-2026-03-06.txt"})
    assert not reused and run.status == "succeeded", run.error
    r = run.result
    assert r["held_on"] == "2026-03-06" and set(r["participants"]) == {"Omar", "Priya", "Karan"}
    created = [c for c in r["commitments"] if c["action"] == "created"]
    assert len(created) == 2  # the invented "book the offsite" promise was dropped by the self-check
    assert gw.calls["meeting.revise"] == 1
    assert {c["speaker"] for c in created} == {"Priya"}  # who actually said it
    assert len(store.tasks) == 2
    assert any(c["needs_clarification"] for c in created)  # "I'll take it" had no date
    assert r["decisions"][0]["speaker"] == "Omar"
    events = [e.event for e in await mgr.events(run.id)]
    assert events[0] == "run_started" and events[-1] == "run_finished" and "step_done" in events


async def test_running_the_same_transcript_again_creates_nothing():
    mgr, gw, _, _, store = make_manager(meeting_handlers())
    first, _ = await mgr.start("meeting", {"transcript": TRANSCRIPT_1})
    again, reused = await mgr.start("meeting", {"transcript": TRANSCRIPT_1})
    assert reused and again.id == first.id
    forced, reused = await mgr.start("meeting", {"transcript": TRANSCRIPT_1}, force=True)  # even a forced re-run
    assert not reused and forced.id != first.id
    assert all(c["action"] in {"unchanged", "unmatched_completion"} for c in forced.result["commitments"])
    assert len(store.meetings) == 1 and len(store.commitments) == 2 and len(store.tasks) == 2


async def test_later_meeting_closes_earlier_commitment_and_its_task():
    mgr, _, _, _, store = make_manager(meeting_handlers())
    await mgr.start("meeting", {"transcript": TRANSCRIPT_1, "source": "mt04-beacon-weekly-sync-2026-03-06.txt"})
    mgr.gateway.handlers["meeting.commitments"] = [
        {"owner": "Priya", "text": "forecast refresh finished", "due": None, "speaker": "Priya",
         "quote": "The forecast refresh is done", "kind": "completed"},
        {"owner": "Karan", "text": "helio extract send", "due": None, "speaker": "Karan",
         "quote": "The helio extract is still pending", "kind": "new"},
    ]
    mgr.gateway.handlers["meeting.decisions"] = []
    run, _ = await mgr.start("meeting", {"transcript": TRANSCRIPT_2, "source": "mt05-beacon-weekly-sync-2026-03-13.txt"})
    actions = {c["action"] for c in run.result["commitments"]}
    assert "closed" in actions
    closed = [c for c in store.commitments.values() if c["status"] == "closed"]
    assert len(closed) == 1 and store.tasks[closed[0]["task_id"]]["status"] == "done"
    assert run.result["trends"]["meetings_analysed"] == 2
    assert run.result["trends"]["commitments"]["closed"] == 1


async def test_optional_branch_failure_gives_partial_result():
    mgr, _, _, _, _ = make_manager(meeting_handlers(**{"meeting.summary": PermanentAgentError("summary model blocked")}))
    run, _ = await mgr.start("meeting", {"transcript": TRANSCRIPT_1})
    assert run.status == "partial"
    assert run.result["failed_parts"][0]["branch"] == "summarize"
    assert run.result["commitments"]  # the important part still happened


async def test_required_branch_temporary_failure_resumes_and_only_reruns_what_failed():
    boom = TemporaryAgentError("rate limited")
    mgr, gw, repo, ckpt, store = make_manager(meeting_handlers(**{"meeting.commitments": Seq([boom, boom, boom, COMMITMENTS_1])}))
    run, _ = await mgr.start("meeting", {"transcript": TRANSCRIPT_1})
    assert run.status == "interrupted" and run.error_kind == "temporary"
    assert gw.calls["meeting.commitments"] == 3  # retried 3 times with backoff, then gave up
    assert "run_retry_later" in [e.event for e in await mgr.events(run.id)]
    summary_calls = gw.calls["meeting.summary"]

    # "service restart": a brand-new manager over the same rows and checkpoints
    mgr2 = RunManager(None, gw, repo=repo, checkpoint_store=ckpt, stores={"meeting": store})
    done = await mgr2.resume(run.id)
    assert done.status == "succeeded", done.error
    assert gw.calls["meeting.summary"] == summary_calls  # finished branches were not run again
    assert len(store.tasks) == 2


async def test_permanent_failure_ends_the_run_without_retries():
    mgr, gw, _, _, _ = make_manager(meeting_handlers(**{"meeting.commitments": ProviderError("bad key", kind="auth")}))
    run, _ = await mgr.start("meeting", {"transcript": TRANSCRIPT_1})
    assert run.status == "failed" and run.error_kind == "permanent"
    assert gw.calls["meeting.commitments"] == 1


async def test_invalid_model_json_is_retried_as_temporary():
    mgr, gw, _, _, _ = make_manager(meeting_handlers(**{"meeting.topics": Seq(["not json at all", {"topics": ["a"], "blockers": []}])}))
    run, _ = await mgr.start("meeting", {"transcript": TRANSCRIPT_1})
    assert run.status == "succeeded" and gw.calls["meeting.topics"] == 2


async def test_self_check_stops_at_the_revision_cap():
    mgr, gw, _, _, _ = make_manager(meeting_handlers(**{"meeting.revise": COMMITMENTS_1[2:3]}))  # keeps returning the bad item
    run, _ = await mgr.start("meeting", {"transcript": TRANSCRIPT_1})
    assert run.status == "succeeded"
    assert gw.calls["meeting.revise"] == 2  # agent_max_revisions
    assert any("no supporting quote" in w for w in run.result["warnings"])


async def test_cancel_between_steps_then_resume():
    mgr, gw, repo, _, store = make_manager(meeting_handlers())
    holder = {}

    def stop_after_summary(_messages):
        holder["run"].cancel_requested = True
        return "A summary."

    gw.handlers["meeting.summary"] = stop_after_summary
    run, _ = await mgr.create("meeting", {"transcript": TRANSCRIPT_1})
    holder["run"] = run
    run = await mgr.execute(run.id)
    assert run.status == "interrupted" and not run.error
    gw.handlers["meeting.summary"] = "A summary."
    run = await mgr.resume(run.id)
    assert run.status == "succeeded" and len(store.tasks) == 2


async def test_replay_and_compare_two_runs():
    mgr, gw, _, _, _ = make_manager(meeting_handlers())
    run, _ = await mgr.start("meeting", {"transcript": TRANSCRIPT_1})
    steps = await mgr.history(run.id)
    before_join = next(s for s in steps if s["next"] == ["join"])
    gw.handlers["meeting.summary"] = "A different summary after replay."
    replay = await mgr.replay(run.id, before_join["checkpoint_id"])
    # the replay resumes at 'join' so summarize is NOT re-run; replay from the fan-out instead
    fan_out = next(s for s in steps if "summarize" in s["next"])
    replay = await mgr.replay(run.id, fan_out["checkpoint_id"])
    assert replay.origin == "replay" and replay.parent_run_id == run.id and replay.status == "succeeded"
    cmp = await mgr.compare(run.id, replay.id)
    assert cmp["result"]["summary"]["same"] is False
    assert any("different summary" in line for line in cmp["result"]["summary"]["diff"])
    assert cmp["result"]["decisions"]["same"] is True


def test_diff_results_lists_added_and_removed():
    d = diff_results({"items": [1, 2], "t": "a"}, {"items": [2, 3], "t": "a"})
    assert d["items"]["only_in_a"] == [1] and d["items"]["only_in_b"] == [3] and d["t"]["same"]


async def test_durable_saver_survives_a_new_process():
    store = MemoryCheckpointStore()
    saver = DurableSaver(store)
    cfg = {"configurable": {"thread_id": "t", "checkpoint_ns": ""}}
    from langgraph.checkpoint.base import empty_checkpoint

    cp = empty_checkpoint()
    await saver.aput(cfg, cp, {"source": "input", "step": -1}, {})
    fresh = DurableSaver(store)  # a restarted service
    got = await fresh.aget_tuple({"configurable": {"thread_id": "t"}})
    assert got is not None and got.checkpoint["id"] == cp["id"]
