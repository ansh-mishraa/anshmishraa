"""Unified chat router: decisions without a database (FakeProvider, no session needed)."""

from __future__ import annotations

import pytest

from app.assistants.kinds import ASSISTANTS
from app.assistants.router import (
    AssistantRouter,
    heuristic_route,
    parse_route,
)
from app.llm.gateway import LLMGateway
from app.llm.ledger import InMemoryLedger
from app.llm.providers import FakeProvider
from app.llm.registry import ModelRegistry
from app.llm.types import ChatMessage, ProviderError, ProviderResponse


def _router(*steps) -> tuple[AssistantRouter, FakeProvider]:
    provider = FakeProvider(list(steps))
    gw = LLMGateway(provider=provider, registry=ModelRegistry(), ledger=InMemoryLedger())
    return AssistantRouter(session=None, gateway=gw), provider  # type: ignore[arg-type]


def test_every_assistant_has_a_description() -> None:
    for kind, cls in ASSISTANTS.items():
        assert cls.description and cls.description != "General conversation." or kind == "chatbot"
    assert {"chatbot", "calendar", "tasks", "notes", "documents", "research", "tabular"} <= set(ASSISTANTS)


def test_parse_route() -> None:
    assert parse_route('{"assistant": "Calendar", "reason": "meeting"}').assistant == "calendar"
    assert parse_route('Sure! {"assistant": "tasks"} done').assistant == "tasks"
    assert parse_route('{"assistant": "teleporter"}') is None
    assert parse_route("no json here") is None
    assert parse_route("[1, 2]") is None


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("What's on my calendar tomorrow?", "calendar"),
        ("Add a task to call the vendor", "tasks"),
        ("Note that the vendor prefers email", "notes"),
        ("What is the total of the budget spreadsheet?", "tabular"),
        ("What does the leave policy document say?", "documents"),
        ("Compare the two charters", "research"),
        ("Good morning!", "chatbot"),
    ],
)
def test_heuristic_fallback(message: str, expected: str) -> None:
    assert heuristic_route(message).assistant == expected


async def test_llm_route_is_used_and_menu_comes_from_registry() -> None:
    router, provider = _router(ProviderResponse('{"assistant": "documents", "reason": "policy"}', 20, 10))
    decision = await router.route("How many leave days do I get?")
    assert decision.assistant == "documents" and decision.method == "llm"
    system = provider.calls[0][1][0].content
    assert all(f"- {k}:" in system for k in ASSISTANTS)
    assert router.last_route_cost > 0


async def test_follow_up_gets_recent_history() -> None:
    router, provider = _router(ProviderResponse('{"assistant": "documents"}', 5, 5))
    recent = [ChatMessage("user", "leave policy 2026?"), ChatMessage("assistant", "25 days [S1]")]
    await router.route("and for 2025?", recent)
    sent = [m.content for m in provider.calls[0][1]]
    assert "leave policy 2026?" in sent and sent[-1] == "and for 2025?"


async def test_garbage_reply_falls_back_to_heuristic() -> None:
    router, _ = _router(ProviderResponse("I think maybe tasks?", 5, 5))
    decision = await router.route("Add a task to renew my passport")
    assert decision.assistant == "tasks" and decision.method == "heuristic"


async def test_provider_outage_never_breaks_routing() -> None:
    router, _ = _router(*[ProviderError("down", kind="server_error")] * 10)
    decision = await router.route("Schedule a meeting with Priya")
    assert decision.assistant == "calendar" and decision.method == "heuristic"
    assert (await router.route("hello there")).assistant == "chatbot"


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Priya: I'll sort that by Friday.\nOmar: Fine.\nKaran: Sure, tomorrow.", "meetings"),
        ("What commitments are still open from the meeting minutes?", "meetings"),
        ("Make a 6 slide deck about Q3 results", "presentations"),
        ("Draft a reply to this email from the vendor", "email"),
        ("Remember that I prefer short answers", "memory"),
        ("Why do you think I prefer Hindi?", "memory"),
    ],
)
def test_heuristic_routes_m7_assistants(message: str, expected: str) -> None:
    assert heuristic_route(message).assistant == expected
