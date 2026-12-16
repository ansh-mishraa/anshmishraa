"""Long-term memory rules, offline (in-memory store, fake clock, scripted LLM)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agents.common import AgentLLM
from app.agents.memory import MemoryService, combine, current_confidence
from app.errors import ConflictError, NotFoundError, ValidationAppError
from app.settings import get_settings
from tests.m7_fakes import MemMemoryStore, ScriptGateway


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 3, 1, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, days: int) -> None:
        self.now += timedelta(days=days)


@pytest.fixture
def mem():
    clock = Clock()
    store = MemMemoryStore()
    return MemoryService(store, settings=get_settings(), clock=clock), store, clock


async def test_same_fact_twice_merges_and_raises_confidence(mem):
    svc, store, _ = mem
    a = await svc.remember("preferred_language", "Hindi", confidence=0.6, source={"type": "chat", "ref": "c1"})
    b = await svc.remember("preferred language", "hindi", confidence=0.6, source={"type": "chat", "ref": "c2"})
    assert a["outcome"] == "created" and b["outcome"] == "merged"
    assert len(store.facts) == 1 and b["fact"]["stored_confidence"] == round(combine(0.6, 0.6), 3)
    assert len(b["fact"]["sources"]) == 2


async def test_same_belief_under_another_slot_name_is_folded(mem):
    svc, store, _ = mem
    await svc.remember("tone", "short, direct emails", "Prefers short, direct emails", confidence=0.6)
    out = await svc.remember("email_style", "short direct emails", "Prefers short, direct emails", confidence=0.6)
    assert out["outcome"] == "merged" and len(store.facts) == 1


async def test_clearly_stronger_new_fact_replaces_old(mem):
    svc, store, clock = mem
    old = await svc.remember("work_city", "Pune", confidence=0.5)
    clock.advance(1)
    new = await svc.remember("work_city", "Mumbai", confidence=0.95)
    assert new["outcome"] == "replaced"
    assert store.facts[old["fact"]["id"]]["status"] == "superseded"
    assert [f["value"] for f in await svc.list(status="active")] == ["Mumbai"]


async def test_close_call_is_a_conflict_that_is_not_used_until_resolved(mem):
    svc, store, _ = mem
    a = await svc.remember("work_city", "Pune", confidence=0.7)
    b = await svc.remember("work_city", "Mumbai", confidence=0.75)
    assert b["outcome"] == "conflict" and b["fact"]["status"] == "conflict"
    assert [f["value"] for f in await svc.relevant("which city do I work in")] == ["Pune"]  # only the settled one
    kept = await svc.resolve_conflict(b["fact"]["id"])
    assert kept["status"] == "active" and kept["pinned"]
    assert store.facts[a["fact"]["id"]]["status"] == "superseded"
    with pytest.raises(ConflictError):
        await svc.resolve_conflict(b["fact"]["id"])


async def test_pinned_fact_is_never_overridden_by_inference(mem):
    svc, _, _ = mem
    a = await svc.remember("timezone", "IST", pinned=True)
    b = await svc.remember("timezone", "PST", confidence=0.99)
    assert b["outcome"] == "conflict"
    assert (await svc.get(a["fact"]["id"]))["status"] == "active"


async def test_confidence_decays_and_consolidate_expires_unpinned_only(mem):
    svc, store, clock = mem
    weak = await svc.remember("hobby", "chess", confidence=0.5)
    kept = await svc.remember("diet", "vegetarian", confidence=0.5, pinned=True)
    clock.advance(get_settings().memory_half_life_days)  # one half-life
    assert (await svc.get(weak["fact"]["id"]))["confidence"] == pytest.approx(0.25, abs=0.01)
    assert (await svc.get(kept["fact"]["id"]))["confidence"] == 0.5
    clock.advance(get_settings().memory_half_life_days)
    assert await svc.relevant("chess hobby") == []  # too faded to be shown to the model
    assert (await svc.consolidate())["expired"] == 1
    assert store.facts[weak["fact"]["id"]]["status"] == "expired" and store.facts[kept["fact"]["id"]]["status"] == "active"


async def test_confirm_refreshes_a_fading_fact(mem):
    svc, _, clock = mem
    f = await svc.remember("hobby", "chess", confidence=0.5)
    clock.advance(180)
    before = (await svc.get(f["fact"]["id"]))["confidence"]
    after = await svc.confirm(f["fact"]["id"])
    assert after["confidence"] > before and after["confidence"] > 0.9


async def test_forget_removes_and_blocks_relearning(mem):
    svc, store, _ = mem
    f = await svc.remember("hobby", "chess")
    await svc.forget(f["fact"]["id"])
    assert not store.facts
    again = await svc.remember("hobby", "Chess")
    assert again["outcome"] == "blocked" and not store.facts
    with pytest.raises(NotFoundError):
        await svc.get(f["fact"]["id"])


async def test_forget_without_block_allows_relearning(mem):
    svc, _, _ = mem
    f = await svc.remember("hobby", "chess")
    await svc.forget(f["fact"]["id"], never_learn_again=False)
    assert (await svc.remember("hobby", "chess"))["outcome"] == "created"


async def test_sensitive_details_are_never_stored(mem):
    svc, store, _ = mem
    with pytest.raises(ValidationAppError):
        await svc.remember("bank", "IBAN GB29NWBK60161331926819")
    with pytest.raises(ValidationAppError):
        await svc.remember("health", "has a medical appointment and takes a prescription")
    assert not store.facts


async def test_correct_settles_the_slot(mem):
    svc, store, _ = mem
    a = await svc.remember("work_city", "Pune", confidence=0.7)
    await svc.remember("work_city", "Mumbai", confidence=0.75)
    fixed = await svc.correct(a["fact"]["id"], "Bengaluru")
    assert fixed["value"] == "Bengaluru" and fixed["pinned"] and fixed["status"] == "active"
    assert sorted(f["status"] for f in store.facts.values()) == ["active", "superseded"]


async def test_why_explains_source_confidence_and_fading(mem):
    svc, _, clock = mem
    f = await svc.remember("hobby", "chess", source={"type": "chat", "ref": "conversation c9"}, confidence=0.8)
    clock.advance(60)
    why = await svc.why(f["fact"]["id"])
    text = why["explanation"]
    assert "chess" in text and "conversation c9" in text and "faded" in text
    assert why["history"][0]["event"] == "created"


async def test_learning_from_text_caps_confidence_and_skips_sensitive(mem):
    svc, store, _ = mem
    gw = ScriptGateway({"memory.extract": [
        {"key": "preferred_language", "value": "Hindi", "statement": "Prefers replies in Hindi", "confidence": 0.99},
        {"key": "account", "value": "IBAN GB29NWBK60161331926819", "statement": "Bank account", "confidence": 0.9},
    ]})
    out = await svc.learn_from_text(AgentLLM(gw), "I prefer Hindi. My IBAN is GB29NWBK60161331926819", source={"type": "chat", "ref": "c1"})
    assert [o["outcome"] for o in out] == ["created", "skipped"]
    fact = next(iter(store.facts.values()))
    assert fact["confidence"] <= 0.8 and fact["sources"][0]["ref"] == "c1"


async def test_relevant_only_returns_on_topic_active_facts(mem):
    svc, _, _ = mem
    await svc.remember("preferred_language", "Hindi", "Prefers replies in Hindi")
    await svc.remember("hobby", "chess", "Plays chess on weekends")
    got = await svc.relevant("please reply in Hindi")
    assert [f["key"] for f in got] == ["preferred_language"]
    assert "Prefers replies in Hindi" in svc.as_prompt_block(got)
    assert svc.as_prompt_block([]) == ""


def test_current_confidence_pinned_does_not_decay():
    now = datetime(2027, 1, 1, tzinfo=timezone.utc)
    fact = {"confidence": 0.8, "pinned": True, "last_confirmed_at": datetime(2020, 1, 1, tzinfo=timezone.utc)}
    assert current_confidence(fact, now, 90) == 0.8
