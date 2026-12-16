from __future__ import annotations

import json
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.paths import PathLayout, get_path_layout
from app.settings import Settings, get_settings


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class ObsEntry:
    entry_id: str
    run_id: str
    name: str
    timestamp: str
    status: str
    duration_ms: float | None = None
    cost: float | None = None
    measures: dict[str, Any] = field(default_factory=dict)


class Observability:
    def __init__(self, layout: PathLayout, run_id: str | None = None) -> None:
        self.layout = layout
        self.run_id = run_id or uuid.uuid4().hex
        self.run_dir = self.layout.runs / self.run_id
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self._events_path = self.run_dir / "events.jsonl"
        self._meta_path = self.run_dir / "meta.json"
        if not self._meta_path.exists():
            self._meta_path.write_text(
                json.dumps({"run_id": self.run_id, "started_at": _utc_now()}, indent=2),
                encoding="utf-8",
            )

    def record(
        self,
        name: str,
        *,
        status: str = "ok",
        duration_ms: float | None = None,
        cost: float | None = None,
        measures: dict[str, Any] | None = None,
    ) -> ObsEntry:
        entry = ObsEntry(
            entry_id=uuid.uuid4().hex,
            run_id=self.run_id,
            name=name,
            timestamp=_utc_now(),
            status=status,
            duration_ms=duration_ms,
            cost=cost,
            measures=self._scrub(measures or {}),
        )
        with self._events_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(asdict(entry), ensure_ascii=False) + "\n")
        return entry

    @contextmanager
    def span(self, name: str, **measures: Any) -> Iterator[dict[str, Any]]:
        started = time.perf_counter()
        bag: dict[str, Any] = {"measures": dict(measures), "cost": None}
        status = "ok"
        try:
            yield bag
        except Exception:
            status = "error"
            raise
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            self.record(
                name,
                status=status,
                duration_ms=duration_ms,
                cost=bag.get("cost"),
                measures=bag.get("measures") or {},
            )

    def read_entries(self) -> list[dict[str, Any]]:
        if not self._events_path.exists():
            return []
        rows: list[dict[str, Any]] = []
        for line in self._events_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows

    def _scrub(self, data: dict[str, Any]) -> dict[str, Any]:
        blocked = {"password", "token", "api_key", "anthropic_api_key", "authorization"}
        clean: dict[str, Any] = {}
        for key, value in data.items():
            if key.lower() in blocked:
                clean[key] = "***"
            elif isinstance(value, dict):
                clean[key] = self._scrub(value)
            else:
                clean[key] = value
        return clean


_current: Observability | None = None


def get_observability(settings: Settings | None = None) -> Observability:
    global _current
    if _current is None:
        cfg = settings or get_settings()
        _current = Observability(get_path_layout(cfg))
    return _current


def start_run(settings: Settings | None = None, run_id: str | None = None) -> Observability:
    global _current
    cfg = settings or get_settings()
    _current = Observability(get_path_layout(cfg), run_id=run_id)
    return _current


def reset_observability() -> None:
    global _current
    _current = None


def find_run_dir(run_id: str, settings: Settings | None = None) -> Path:
    layout = get_path_layout(settings or get_settings())
    path = layout.runs / run_id
    if not path.is_dir():
        raise FileNotFoundError(f"No observability run found for id={run_id}")
    return path
