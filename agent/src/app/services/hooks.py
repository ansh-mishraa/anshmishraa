from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from typing import Any

from app.observability import get_observability
from app.paths import get_path_layout
from app.settings import Settings, get_settings


def emit_hook(event: str, payload: dict[str, Any], settings: Settings | None = None) -> None:
    cfg = settings or get_settings()
    layout = get_path_layout(cfg)
    hooks_dir = layout.root / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "event": event,
        "payload": payload,
    }
    path = hooks_dir / "events.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    get_observability().record("hook.emit", status="ok", measures={"event": event})

    cmd = (cfg.hook_command or "").strip()
    if not cmd:
        return
    try:
        subprocess.run(
            cmd,
            shell=True,
            input=json.dumps(record),
            text=True,
            timeout=5,
            check=False,
        )
    except Exception as exc:
        get_observability().record(
            "hook.command_failed",
            status="error",
            measures={"error": str(exc)[:200]},
        )
