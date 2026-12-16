from __future__ import annotations

import logging

import pytest
from httpx import ASGITransport, AsyncClient

from app.assistants.base import parse_action
from app.llm.context import build_context, is_commitment
from app.llm.gateway import LLMGateway, check_default_model_change
from app.llm.ledger import InMemoryLedger
from app.llm.providers import FakeProvider
from app.llm.redact import redact_text
from app.llm.registry import ModelRegistry, ModelSpec
from app.llm.types import (
    ChatMessage,
    FallbackExhaustedError,
    ModelBlockedError,
    ProviderError,
    ProviderResponse,
)
from app.main import create_app
from app.settings import get_settings

MSGS = [ChatMessage("user", "hello")]


def _gateway(provider: FakeProvider, ledger: InMemoryLedger | None = None, **overrides):
    base = get_settings().model_copy(
        update={
            "default_model": "claude-sonnet-4-5",
            "fallback_model": "claude-haiku-4-5",
            "llm_max_retries": 1,
            "llm_retry_wait_ms": 0,
            **overrides,
        }
    )
    sleeps: list[float] = []

    async def fake_sleep(s: float) -> None:
        sleeps.append(s)

    gw = LLMGateway(
        provider=provider,
        registry=ModelRegistry(),
        ledger=ledger,
        settings_fn=lambda: base,
        sleep=fake_sleep,
    )
    gw.sleeps = sleeps  # type: ignore[attr-defined]
    return gw


async def test_success_costs_and_ledger() -> None:
    ledger = InMemoryLedger()
    provider = FakeProvider([ProviderResponse("hi", 1_000_000, 1_000_000)])
    result = await _gateway(provider, ledger).complete(MSGS)
    assert result.model_id == "claude-sonnet-4-5"
    assert result.cost_usd == pytest.approx(3.0 + 15.0)  # sonnet price per 1M in + 1M out
    assert await ledger.total_cost() == pytest.approx(18.0)
    assert ledger.entries[0].success is True


async def test_retry_then_fallback() -> None:
    ledger = InMemoryLedger()
    provider = FakeProvider(
        [
            ProviderError("429", kind="rate_limit"),  # sonnet attempt 1
            ProviderError("429", kind="rate_limit"),  # sonnet retry
            ProviderResponse("from haiku", 100, 50),  # fallback
        ]
    )
    gw = _gateway(provider, ledger)
    result = await gw.complete(MSGS)
    assert result.model_id == "claude-haiku-4-5"
    assert result.fallbacks_used == ["claude-sonnet-4-5"]
    assert [m for m, _ in provider.calls] == [
        "claude-sonnet-4-5",
        "claude-sonnet-4-5",
        "claude-haiku-4-5",
    ]
    assert len(gw.sleeps) == 1  # waited once between the sonnet attempts
    assert ledger.entries[0].fallbacks == ["claude-sonnet-4-5"]


async def test_exhausted_reports_what_was_tried() -> None:
    ledger = InMemoryLedger()
    provider = FakeProvider([ProviderError("down", kind="server_error")] * 4)
    with pytest.raises(FallbackExhaustedError) as err:
        await _gateway(provider, ledger).complete(MSGS)
    tried = err.value.tried
    assert {t.model_id for t in tried} == {"claude-sonnet-4-5", "claude-haiku-4-5"}
    assert len(tried) == 4
    assert ledger.entries[-1].success is False
    assert ledger.entries[-1].error_kind == "exhausted"


async def test_non_fallback_error_raises_immediately() -> None:
    provider = FakeProvider([ProviderError("bad key", kind="auth")])
    with pytest.raises(ProviderError):
        await _gateway(provider).complete(MSGS)
    assert len(provider.calls) == 1  # no retry, no fallback


async def test_fallback_order_is_user_tunable() -> None:
    provider = FakeProvider(
        [ProviderError("x", kind="timeout"), ProviderResponse("ok", 1, 1)]
    )
    gw = _gateway(
        provider,
        llm_max_retries=0,
        llm_fallback_order="claude-haiku-4-5",
        default_model="claude-sonnet-4-5",
    )
    result = await gw.complete(MSGS)
    assert result.model_id == "claude-haiku-4-5"


async def test_disabled_model_blocked() -> None:
    with pytest.raises(ModelBlockedError):
        await _gateway(FakeProvider()).complete(MSGS, model="claude-opus-4-1")


def test_default_model_change_blocks_and_warns() -> None:
    reg = ModelRegistry()
    blocked = check_default_model_change(reg, current="claude-haiku-4-5", new="claude-opus-4-1")
    assert blocked.allowed is False  # disabled in registry
    assert check_default_model_change(reg, current="claude-haiku-4-5", new="nope").allowed is False

    reg.set_enabled("claude-opus-4-1", True)
    pricey = check_default_model_change(reg, current="claude-haiku-4-5", new="claude-opus-4-1")
    assert pricey.allowed is True
    assert any("more than" in w for w in pricey.warnings)
    assert any("stronger" in w for w in pricey.warnings)

    cheap = check_default_model_change(reg, current="claude-sonnet-4-5", new="claude-haiku-4-5")
    assert cheap.allowed is True and cheap.warnings == []


def test_cost_math_custom_prices() -> None:
    spec = ModelSpec("anthropic", "m", True, 2.0, 10.0)
    assert spec.cost(500_000, 100_000) == pytest.approx(1.0 + 1.0)


async def test_key_never_in_ledger_or_logs(caplog: pytest.LogCaptureFixture) -> None:
    settings = get_settings()
    secret = settings.anthropic_api_key.get_secret_value()
    leaky = [ChatMessage("user", f"my key is {secret} and also sk-ant-abcdefghijkl123456")]
    ledger = InMemoryLedger()
    provider = FakeProvider([ProviderResponse(f"echo {secret}", 5, 5)])
    with caplog.at_level(logging.DEBUG):
        await _gateway(provider, ledger).complete(leaky)
    entry = ledger.entries[0]
    assert secret not in entry.input_text and secret not in entry.output_text
    assert "sk-ant-abcdefghijkl123456" not in entry.input_text
    assert secret not in caplog.text


async def test_models_endpoint_never_returns_key() -> None:
    secret = get_settings().anthropic_api_key.get_secret_value()
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        headers = {"Authorization": "Bearer test-api-token"}
        r = await client.get("/v1/llm/models", headers=headers)
        assert r.status_code == 200
        body = r.json()
        assert secret not in r.text
        assert any(m["is_default"] for m in body)
        assert all("input_per_mtok" in m for m in body)

        blocked = await client.put(
            "/v1/llm/default", headers=headers, json={"model_id": "claude-opus-4-1"}
        )
        assert blocked.status_code == 409

        ok = await client.put(
            "/v1/llm/default", headers=headers, json={"model_id": "claude-haiku-4-5"}
        )
        assert ok.status_code == 200
        assert get_settings().default_model == "claude-haiku-4-5"


def test_redact_text() -> None:
    out = redact_text("mail a@b.com card 4111 1111 1111 1111 key sk-ant-xxxxxxxxxxxx")
    assert "a@b.com" not in out and "4111" not in out and "sk-ant" not in out


def test_parse_action() -> None:
    text, action = parse_action('Sure.\nACTION {"tool": "create_task", "args": {"title": "x"}}')
    assert text == "Sure."
    assert action == {"tool": "create_task", "args": {"title": "x"}}
    assert parse_action("no action here") == ("no action here", None)
    assert parse_action("ACTION {not json}")[1] is None


def test_context_keeps_early_commitments() -> None:
    """Diego scenario: an early promise must survive truncation of a long chat."""
    early = ChatMessage("user", "I promise to send Anita the weekly summary every Friday by 4pm.")
    filler = [ChatMessage("user" if i % 2 == 0 else "assistant", f"chit chat number {i} " * 20) for i in range(60)]
    msgs = [ChatMessage("system", "be brief"), early, *filler, ChatMessage("user", "what's next?")]
    out = build_context(msgs, max_chars=2000)
    contents = [m.content for m in out]
    assert early.content in contents
    assert "what's next?" in contents
    assert any("earlier messages omitted" in c for c in contents)
    assert sum(len(c) for c in contents) < 2600
    assert is_commitment(early)


def test_context_noop_when_short() -> None:
    msgs = [ChatMessage("user", "hi"), ChatMessage("assistant", "hello")]
    assert build_context(msgs, max_chars=1000) == msgs
