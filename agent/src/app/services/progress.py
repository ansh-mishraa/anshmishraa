from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any


@dataclass
class ProgressEvent:
    topic: str
    event: str
    payload: dict[str, Any]
    ts: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ProgressBus:
    """In-process pub/sub for SSE progress multiplexing."""

    def __init__(self) -> None:
        self._subs: dict[str, list[asyncio.Queue[ProgressEvent | None]]] = defaultdict(list)
        self._lock = asyncio.Lock()

    async def publish(self, topic: str, event: str, payload: dict[str, Any] | None = None) -> ProgressEvent:
        msg = ProgressEvent(
            topic=topic,
            event=event,
            payload=payload or {},
            ts=datetime.now(timezone.utc).isoformat(),
        )
        async with self._lock:
            queues = list(self._subs.get(topic, []))
            queues.extend(self._subs.get("*", []))
        for q in queues:
            await q.put(msg)
        return msg

    async def subscribe(self, topic: str = "*") -> asyncio.Queue[ProgressEvent | None]:
        q: asyncio.Queue[ProgressEvent | None] = asyncio.Queue(maxsize=256)
        async with self._lock:
            self._subs[topic].append(q)
        return q

    async def unsubscribe(self, topic: str, q: asyncio.Queue[ProgressEvent | None]) -> None:
        async with self._lock:
            subs = self._subs.get(topic, [])
            if q in subs:
                subs.remove(q)


_bus: ProgressBus | None = None


def get_progress_bus() -> ProgressBus:
    global _bus
    if _bus is None:
        _bus = ProgressBus()
    return _bus


def reset_progress_bus() -> None:
    global _bus
    _bus = None
