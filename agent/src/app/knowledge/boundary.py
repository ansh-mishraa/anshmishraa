"""Knowledge access boundary = the M3 workspace boundary (WORKSPACE_ROOTS).

Nothing outside those roots is indexed or served. On top of that, folder names in
KNOWLEDGE_DENIED_DIRS (accountant, journal, workspace-old) are skipped even inside a root,
and every retrieval re-checks the boundary, so removing a root stops its documents answering.
"""

from __future__ import annotations

from pathlib import Path

from app.services.files import FileService, PathNotAllowedError
from app.settings import Settings, get_settings

# Same error (and HTTP 403) as the M3 file API.
KnowledgeBoundaryError = PathNotAllowedError


def denied_dir_names(settings: Settings | None = None) -> set[str]:
    raw = (settings or get_settings()).knowledge_denied_dirs
    return {p.strip().lower() for p in raw.split(",") if p.strip()}


def resolve_root(user_path: str | Path, settings: Settings | None = None) -> Path:
    """Resolved folder if it is inside WORKSPACE_ROOTS, else PathNotAllowedError."""
    return FileService(settings).resolve_allowed(user_path)


def _containing_root(path: Path, settings: Settings | None, within: list[Path] | None) -> Path | None:
    roots = within if within is not None else (settings or get_settings()).workspace_root_list()
    resolved = path.resolve()
    for root in roots:
        try:
            resolved.relative_to(root.resolve())
            return root.resolve()
        except ValueError:
            continue
    return None


def is_denied(path: Path, root: Path, settings: Settings | None = None) -> bool:
    """True if any folder between `root` and the file is on the deny list."""
    try:
        parts = path.resolve().relative_to(root.resolve()).parts
    except ValueError:
        return True
    denied = denied_dir_names(settings)
    return any(part.lower() in denied for part in parts[:-1])


def path_is_allowed(
    path: str | Path, settings: Settings | None = None, within: list[Path] | None = None
) -> bool:
    """Read-time check. `within` narrows further (e.g. one assistant limited to one folder),
    but a path must always also be inside the global workspace roots."""
    p = Path(path)
    workspace = _containing_root(p, settings, None)
    if workspace is None:
        return False
    if within is not None and _containing_root(p, settings, within) is None:
        return False
    return not is_denied(p, workspace, settings)
