from __future__ import annotations

import threading
from typing import Any

_lock = threading.Lock()
_store: dict[str, Any] = {}


def get_cached(key: str) -> Any | None:
    with _lock:
        return _store.get(key)


def put_cached(key: str, value: Any) -> None:
    with _lock:
        if key not in _store:
            _store[key] = value


def clear() -> None:
    with _lock:
        _store.clear()
