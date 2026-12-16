from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Conversation, Message
from app.db.repositories import MessageRepository
from app.errors import NotFoundError
from app.llm.context import build_context
from app.llm.gateway import LLMGateway
from app.llm.types import ChatMessage
from app.settings import get_settings

logger = logging.getLogger(__name__)

ToolFn = Callable[[dict[str, Any]], Awaitable[Any]]

_ACTION = re.compile(r"^ACTION\s+(\{.*\})\s*$", re.MULTILINE)


@dataclass
class AssistantReply:
    conversation_id: str
    text: str
    model_id: str
    cost_usd: float
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    run_id: str | None = None


def parse_action(text: str) -> tuple[str, dict[str, Any] | None]:
    """Pull one `ACTION {json}` line out of a model reply. Returns (clean_text, action)."""
    match = _ACTION.search(text)
    if not match:
        return text, None
    try:
        action = json.loads(match.group(1))
    except json.JSONDecodeError:
        return text, None
    if not isinstance(action, dict) or "tool" not in action:
        return text, None
    clean = (text[: match.start()] + text[match.end():]).strip()
    return clean, action


class BaseAssistant:
    kind = "chatbot"
    purpose = "assistant.chatbot"
    # One line used by the router to decide when this assistant should handle a message.
    description = "General conversation."

    def __init__(self, session: AsyncSession, gateway: LLMGateway) -> None:
        self.session = session
        self.gateway = gateway
        self.messages = MessageRepository(session)

    # subclasses override ------------------------------------------------

    async def system_prompt(self) -> str:
        return "You are a helpful local desktop assistant. Be concise and accurate."

    def tools(self) -> dict[str, ToolFn]:
        return {}

    # long-term memory ---------------------------------------------------

    def memory(self):
        from app.agents.memory import MemoryService
        from app.agents.stores import DbMemoryStore

        return MemoryService(DbMemoryStore(self.session))

    async def _with_memory(self, system: str, text: str) -> str:
        """Add the few memories that matter for this message. Never blocks the reply."""
        if not get_settings().memory_inject:
            return system
        try:
            svc = self.memory()
            block = svc.as_prompt_block(await svc.relevant(text))
        except Exception as exc:  # noqa: BLE001 - memory is a bonus, not a dependency
            logger.warning("memory lookup failed", extra={"error": str(exc)})
            return system
        return f"{system}\n\n{block}" if block else system

    async def _maybe_learn(self, text: str, conversation_id: str) -> None:
        if not get_settings().memory_auto_learn:
            return
        try:
            from app.agents.common import AgentLLM

            await self.memory().learn_from_text(
                AgentLLM(self.gateway), text, source={"type": "chat", "ref": f"conversation {conversation_id}"}
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("memory learning failed", extra={"error": str(exc)})

    # shared flow --------------------------------------------------------

    async def _history(self, conversation_id: str) -> list[ChatMessage]:
        rows = await self.session.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.asc())
        )
        return [ChatMessage(r.role, r.content) for r in rows]  # type: ignore[arg-type]

    async def _ensure_conversation(self, conversation_id: str | None, title: str) -> str:
        if conversation_id is None:
            conv = Conversation(title=title[:80] or "chat")
            self.session.add(conv)
            await self.session.flush()
            return conv.id
        if await self.session.get(Conversation, conversation_id) is None:
            raise NotFoundError(f"Conversation not found: {conversation_id}")
        return conversation_id

    async def _open_turn(
        self, text: str, conversation_id: str | None
    ) -> tuple[str, list[ChatMessage]]:
        """Shared by assistants that build their own prompt: ensure conversation, save user msg."""
        conv_id = await self._ensure_conversation(conversation_id, text)
        history = await self._history(conv_id)
        await self.messages.create(conversation_id=conv_id, role="user", content=text)
        return conv_id, history

    async def _close_turn(self, conv_id: str, reply_text: str) -> None:
        await self.messages.create(conversation_id=conv_id, role="assistant", content=reply_text)

    async def chat(self, text: str, *, conversation_id: str | None = None) -> AssistantReply:
        conv_id = await self._ensure_conversation(conversation_id, text)
        history = await self._history(conv_id)
        await self.messages.create(conversation_id=conv_id, role="user", content=text)

        system = await self._with_memory(await self.system_prompt(), text)
        prompt = [ChatMessage("system", system), *history, ChatMessage("user", text)]
        prompt = build_context(prompt, max_chars=get_settings().llm_context_max_chars)

        result = await self.gateway.complete(prompt, purpose=self.purpose)
        reply_text, action = parse_action(result.text)
        tool_calls: list[dict[str, Any]] = []

        if action is not None:
            tool = self.tools().get(str(action["tool"]))
            if tool is None:
                reply_text += f"\n(I can't do '{action['tool']}'.)"
            else:
                outcome = await tool(action.get("args") or {})
                tool_calls.append({"tool": action["tool"], "args": action.get("args") or {}, "result": outcome})
                reply_text = (reply_text + f"\n{outcome}").strip()

        await self.messages.create(conversation_id=conv_id, role="assistant", content=reply_text)
        await self._maybe_learn(text, conv_id)
        return AssistantReply(
            conversation_id=conv_id,
            text=reply_text,
            model_id=result.model_id,
            cost_usd=result.cost_usd,
            tool_calls=tool_calls,
        )
