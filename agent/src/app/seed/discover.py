from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

Route = Literal[
    "db.notes",
    "db.tasks",
    "db.calendar",
    "db.conversations",
    "db.memory_profile",
    "db.memory_feedback",
    "disk",
]


@dataclass(frozen=True)
class SeedFile:
    rel: str
    abs_path: Path
    bytes: int
    route: Route
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "abs_path": str(self.abs_path),
        }


def _posix_rel(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def classify(rel: str) -> tuple[Route, str]:
    """Map a seed-relative path to a seed destination."""
    lower = rel.lower()
    name = Path(lower).name

    if lower == "notes/notes.json":
        return "db.notes", "structured notes → notes table"
    if lower == "tasks/tasks.json":
        return "db.tasks", "structured tasks → tasks table"
    if lower == "calendar/events.json":
        return "db.calendar", "structured events → calendar_events"
    if lower.startswith("conversations/") and lower.endswith(".json"):
        return "db.conversations", "chat transcript → conversations/messages"

    if lower in {"profile/profile.json", "profile/personas.json"}:
        return "db.memory_profile", "persona/profile → memory_items (+ disk mirror)"
    if name == "feedback-samples.json":
        return "db.memory_feedback", "eval labels → memory_items (+ disk mirror)"

    return "disk", "mirrored under DATA_DIR/seed (RAG/tools/fixtures later)"


def discover_seed_files(seed_root: Path) -> list[SeedFile]:
    root = seed_root.resolve()
    if not root.is_dir():
        return []
    files: list[SeedFile] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        # skip junk
        if path.name.startswith(".") or path.name == "Thumbs.db":
            continue
        rel = _posix_rel(path, root)
        route, reason = classify(rel)
        files.append(
            SeedFile(
                rel=rel,
                abs_path=path,
                bytes=path.stat().st_size,
                route=route,
                reason=reason,
            )
        )
    return files


def summarize(files: list[SeedFile]) -> dict[str, Any]:
    by_route: dict[str, int] = {}
    empty = []
    for f in files:
        by_route[f.route] = by_route.get(f.route, 0) + 1
        if f.bytes == 0:
            empty.append(f.rel)
    return {
        "file_count": len(files),
        "by_route": by_route,
        "empty_files": empty,
        "files": [f.to_dict() for f in files],
    }
