"""Short-term memory: fit a conversation into a budget without losing early commitments."""

from __future__ import annotations

import re

from app.llm.types import ChatMessage

_COMMITMENT = re.compile(
    r"\b(promise[ds]?|commit(?:ted|ment)?|remind|remember|deadline|must|always|never|"
    r"every\s+\w+|by\s+(?:\d|mon|tue|wed|thu|fri|sat|sun|end of)|birthday|allerg\w+|"
    r"don'?t forget|need to)\b",
    re.IGNORECASE,
)


def is_commitment(message: ChatMessage) -> bool:
    return message.role in ("user", "assistant") and bool(_COMMITMENT.search(message.content))


def build_context(messages: list[ChatMessage], *, max_chars: int) -> list[ChatMessage]:
    """
    Keep system messages, pin commitment-like messages, then fill remaining budget with
    the most recent turns. Dropped middle turns are replaced by a one-line note.
    """
    if sum(len(m.content) for m in messages) <= max_chars:
        return list(messages)

    keep: set[int] = set()
    budget = max_chars

    for i, m in enumerate(messages):
        if m.role == "system":
            keep.add(i)
            budget -= len(m.content)

    pinned = [i for i, m in enumerate(messages) if i not in keep and is_commitment(m)]
    for i in pinned:
        cost = len(messages[i].content)
        if budget - cost >= 0:
            keep.add(i)
            budget -= cost

    for i in range(len(messages) - 1, -1, -1):
        if i in keep:
            continue
        cost = len(messages[i].content)
        if budget - cost < 0:
            break
        keep.add(i)
        budget -= cost

    out: list[ChatMessage] = []
    omitted = 0
    for i, m in enumerate(messages):
        if i in keep:
            if omitted:
                out.append(ChatMessage("system", f"[{omitted} earlier messages omitted for length]"))
                omitted = 0
            out.append(m)
        else:
            omitted += 1
    if omitted:
        out.append(ChatMessage("system", f"[{omitted} earlier messages omitted for length]"))
    return out
