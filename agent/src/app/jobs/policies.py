from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal

MissedPolicy = Literal["run_late", "drop", "merge"]

# Default missed-work policy per job kind (gap G8)
DEFAULT_MISSED_POLICY: dict[str, MissedPolicy] = {
    "echo": "run_late",
    "sleep": "drop",
    "reminder": "run_late",
    "daily_briefing": "merge",
    "import_upload": "run_late",
    "stream_demo": "drop",
    "index_folder": "merge",  # many missed re-index requests collapse into one
    "agent_run": "run_late",  # an analysis the user asked for is still wanted after downtime
}


def resolve_missed_policy(kind: str, override: str | None = None) -> MissedPolicy:
    if override in ("run_late", "drop", "merge"):
        return override  # type: ignore[return-value]
    return DEFAULT_MISSED_POLICY.get(kind, "run_late")


def apply_missed_policy(
    *,
    policy: MissedPolicy,
    scheduled_for: datetime,
    now: datetime | None = None,
    merge_window: timedelta = timedelta(hours=1),
) -> str:
    """
    Decide what to do with a due job that was missed while offline.

    Returns: enqueue | drop | merge
    """
    now = now or datetime.now(timezone.utc)
    if scheduled_for.tzinfo is None:
        scheduled_for = scheduled_for.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    if scheduled_for > now:
        return "enqueue"

    if policy == "run_late":
        return "enqueue"
    if policy == "drop":
        return "drop"
    # merge: only enqueue if still within window of "now"
    if now - scheduled_for <= merge_window:
        return "enqueue"
    return "drop"


def backoff_seconds(attempt: int, *, cap: int = 60) -> int:
    return min(cap, 2 ** max(1, attempt))
