from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Hashable


@dataclass
class _Entry:
    value: Any
    expires_at: float


class TtlCache:
    def __init__(self, default_ttl: float = 30.0) -> None:
        self.default_ttl = default_ttl
        self._store: dict[Hashable, _Entry] = {}

    def get(self, key: Hashable) -> Any | None:
        entry = self._store.get(key)
        if entry is None:
            return None
        if entry.expires_at < time.monotonic():
            self._store.pop(key, None)
            return None
        return entry.value

    def set(self, key: Hashable, value: Any, ttl: float | None = None) -> None:
        self._store[key] = _Entry(value=value, expires_at=time.monotonic() + (ttl or self.default_ttl))

    def invalidate(self, prefix: str | None = None) -> None:
        if prefix is None:
            self._store.clear()
            return
        doomed = [k for k in self._store if str(k).startswith(prefix)]
        for k in doomed:
            self._store.pop(k, None)


_cache: TtlCache | None = None


def get_cache() -> TtlCache:
    global _cache
    if _cache is None:
        from app.settings import get_settings

        _cache = TtlCache(default_ttl=float(get_settings().cache_ttl_seconds))
    return _cache


def reset_cache() -> None:
    global _cache
    _cache = None
