"""The single entry point for every LLM call. Nothing else may talk to a provider."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from app.llm.ledger import Ledger, UsageEntry
from app.llm.providers import AnthropicProvider, Provider
from app.llm.redact import redact_text
from app.llm.registry import ModelRegistry, get_registry
from app.llm.types import (
    AttemptRecord,
    ChatMessage,
    FallbackExhaustedError,
    LLMResult,
    ModelBlockedError,
    ProviderError,
)
from app.observability import get_observability
from app.settings import Settings, get_settings

logger = logging.getLogger("app.llm")

SleepFn = Callable[[float], Awaitable[None]]

PRICE_WARN_RATIO = 2.0


@dataclass
class ModelChangeCheck:
    allowed: bool
    warnings: list[str] = field(default_factory=list)
    reason: str | None = None


def check_default_model_change(
    registry: ModelRegistry, *, current: str, new: str
) -> ModelChangeCheck:
    """Block unavailable/disabled models; warn when the new one is much pricier/stronger."""
    if not registry.has(new):
        return ModelChangeCheck(False, reason=f"Unknown model: {new}")
    spec = registry.get(new)
    if not spec.enabled:
        return ModelChangeCheck(False, reason=f"Model is disabled: {new}")

    warnings: list[str] = []
    if registry.has(current):
        old = registry.get(current)
        old_cost = old.input_per_mtok + old.output_per_mtok
        new_cost = spec.input_per_mtok + spec.output_per_mtok
        if old_cost > 0 and new_cost / old_cost >= PRICE_WARN_RATIO:
            warnings.append(
                f"{new} costs about {new_cost / old_cost:.1f}x more than {current}"
            )
        if spec.tier > old.tier:
            warnings.append(f"{new} is a stronger (higher-tier) model than {current}")
    return ModelChangeCheck(True, warnings=warnings)


def _csv(value: str) -> list[str]:
    return [p.strip() for p in value.split(",") if p.strip()]


class LLMGateway:
    def __init__(
        self,
        *,
        provider: Provider | None = None,
        registry: ModelRegistry | None = None,
        ledger: Ledger | None = None,
        settings_fn: Callable[[], Settings] = get_settings,
        sleep: SleepFn = asyncio.sleep,
    ) -> None:
        self.provider: Provider = provider or AnthropicProvider()
        self.registry = registry or get_registry()
        self.ledger = ledger
        self._settings_fn = settings_fn
        self._sleep = sleep

    # -- model selection -------------------------------------------------

    def fallback_chain(self, primary: str) -> list[str]:
        s = self._settings_fn()
        order = _csv(s.llm_fallback_order) or ([s.fallback_model] if s.fallback_model else [])
        chain: list[str] = []
        for model_id in [primary, *order]:
            if model_id in chain or not self.registry.has(model_id):
                continue
            if not self.registry.get(model_id).enabled:
                continue
            chain.append(model_id)
        return chain

    # -- main entry ------------------------------------------------------

    async def complete(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        purpose: str = "chat",
        max_tokens: int = 1024,
    ) -> LLMResult:
        s = self._settings_fn()
        requested = model or s.default_model
        if not self.registry.has(requested) or not self.registry.get(requested).enabled:
            raise ModelBlockedError(f"Model unavailable or disabled: {requested}")

        chain = self.fallback_chain(requested)
        fallback_on = set(_csv(s.llm_fallback_on))
        retries = max(0, s.llm_max_retries)
        wait_s = max(0, s.llm_retry_wait_ms) / 1000.0

        tried: list[AttemptRecord] = []
        total_attempts = 0
        for idx, model_id in enumerate(chain):
            for attempt in range(1, retries + 2):
                total_attempts += 1
                try:
                    resp = await self.provider.complete(
                        model_id=model_id, messages=messages, max_tokens=max_tokens
                    )
                except ProviderError as exc:
                    tried.append(AttemptRecord(model_id, attempt, exc.kind, exc.message))
                    if exc.kind not in fallback_on:
                        await self._record(
                            messages, "", requested, model_id, 0, 0, 0.0, False,
                            exc.kind, chain[:idx], total_attempts, purpose,
                        )
                        raise
                    if attempt <= retries:
                        await self._sleep(wait_s)
                    continue

                spec = self.registry.get(model_id)
                cost = spec.cost(resp.input_tokens, resp.output_tokens)
                await self._record(
                    messages, resp.text, requested, model_id, resp.input_tokens,
                    resp.output_tokens, cost, True, None, chain[:idx], total_attempts, purpose,
                )
                return LLMResult(
                    text=resp.text,
                    model_id=model_id,
                    input_tokens=resp.input_tokens,
                    output_tokens=resp.output_tokens,
                    cost_usd=cost,
                    fallbacks_used=chain[:idx],
                    attempts=total_attempts,
                )

        await self._record(
            messages, "", requested, requested, 0, 0, 0.0, False,
            "exhausted", chain, total_attempts, purpose,
        )
        raise FallbackExhaustedError(tried)

    # -- ledger ----------------------------------------------------------

    async def _record(
        self,
        messages: list[ChatMessage],
        output: str,
        requested: str,
        used: str,
        in_tok: int,
        out_tok: int,
        cost: float,
        success: bool,
        error_kind: str | None,
        failed_models: list[str],
        attempts: int,
        purpose: str,
    ) -> None:
        s = self._settings_fn()
        secrets = s.secret_values()
        entry = UsageEntry(
            run_id=get_observability().run_id,
            purpose=purpose,
            model_id=used,
            requested_model=requested,
            input_text=redact_text("\n".join(f"{m.role}: {m.content}" for m in messages), secrets=secrets),
            output_text=redact_text(output, secrets=secrets),
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=cost,
            success=success,
            error_kind=error_kind,
            fallbacks=list(failed_models),
            attempts=attempts,
        )
        get_observability().record(
            "llm.call",
            status="ok" if success else "error",
            cost=cost,
            measures={
                "model": used,
                "requested": requested,
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "attempts": attempts,
                "fallbacks": list(failed_models),
                "error_kind": error_kind,
                "purpose": purpose,
            },
        )
        logger.info(
            # %s only: the log redaction filter stringifies args, which breaks numeric formats
            "llm call model=%s requested=%s ok=%s tokens=%s/%s cost=%s",
            used, requested, success, in_tok, out_tok, f"{cost:.6f}",
        )
        if self.ledger is not None:
            await self.ledger.record(entry)
