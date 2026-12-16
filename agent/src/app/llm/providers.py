from __future__ import annotations

from collections import deque
from typing import Protocol

from app.llm.types import ChatMessage, ProviderError, ProviderResponse
from app.settings import get_settings


class Provider(Protocol):
    async def complete(
        self, *, model_id: str, messages: list[ChatMessage], max_tokens: int
    ) -> ProviderResponse: ...


def classify_exception(exc: Exception) -> str:
    """Map a provider SDK exception to a coarse kind used by fallback rules."""
    name = type(exc).__name__.lower()
    text = str(exc).lower()
    if "ratelimit" in name or "429" in text:
        return "rate_limit"
    if "timeout" in name or "timed out" in text:
        return "timeout"
    if "overloaded" in text or "529" in text:
        return "overloaded"
    if "authentication" in name or "401" in text or "permission" in name:
        return "auth"
    if "badrequest" in name or "400" in text:
        return "bad_request"
    if "notfound" in name or "404" in text:
        return "unavailable"
    return "server_error"


class AnthropicProvider:
    """LangChain ChatAnthropic behind the gateway. Key comes from env settings only."""

    async def complete(
        self, *, model_id: str, messages: list[ChatMessage], max_tokens: int
    ) -> ProviderResponse:
        from langchain_anthropic import ChatAnthropic
        from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

        api_key = get_settings().require_anthropic_api_key()
        model = ChatAnthropic(
            model=model_id,
            api_key=api_key,  # type: ignore[arg-type]
            max_tokens=max_tokens,
            max_retries=0,  # retries live in the gateway
        )
        lc: list = []
        for m in messages:
            if m.role == "system":
                lc.append(SystemMessage(content=m.content))
            elif m.role == "assistant":
                lc.append(AIMessage(content=m.content))
            else:
                lc.append(HumanMessage(content=m.content))
        try:
            reply = await model.ainvoke(lc)
        except Exception as exc:  # noqa: BLE001 — normalised to ProviderError
            raise ProviderError(type(exc).__name__, kind=classify_exception(exc)) from None
        usage = getattr(reply, "usage_metadata", None) or {}
        text = reply.content if isinstance(reply.content, str) else "".join(
            p.get("text", "") if isinstance(p, dict) else str(p) for p in reply.content
        )
        return ProviderResponse(
            text=text,
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
        )


class FakeProvider:
    """Scripted provider for offline tests. Each script step is a response or an exception."""

    def __init__(self, script: list[ProviderResponse | ProviderError] | None = None) -> None:
        self._script: deque[ProviderResponse | ProviderError] = deque(script or [])
        self.calls: list[tuple[str, list[ChatMessage]]] = []

    def push(self, step: ProviderResponse | ProviderError) -> None:
        self._script.append(step)

    async def complete(
        self, *, model_id: str, messages: list[ChatMessage], max_tokens: int
    ) -> ProviderResponse:
        self.calls.append((model_id, list(messages)))
        if not self._script:
            return ProviderResponse(text="ok", input_tokens=10, output_tokens=5)
        step = self._script.popleft()
        if isinstance(step, ProviderError):
            raise step
        return step
