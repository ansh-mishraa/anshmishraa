"""documents-catalog.json labels (group / project / category / sensitivity) and doc families."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

SENSITIVITY_ORDER = ["Public", "Internal", "Confidential", "Restricted"]
DEFAULT_SENSITIVITY = "Internal"


def sensitivity_rank(label: str | None) -> int:
    try:
        return SENSITIVITY_ORDER.index(label or DEFAULT_SENSITIVITY)
    except ValueError:
        return SENSITIVITY_ORDER.index("Restricted")  # unknown label => treat as most sensitive


def allowed_sensitivities(max_label: str) -> list[str]:
    rank = sensitivity_rank(max_label)
    return SENSITIVITY_ORDER[: rank + 1]


@dataclass
class CatalogEntry:
    group: str | None
    project: str | None
    category: str | None
    sensitivity: str


class Catalog:
    def __init__(self, entries: dict[str, CatalogEntry] | None = None) -> None:
        self.entries = entries or {}

    def lookup(self, rel_path: str) -> CatalogEntry | None:
        """Catalog paths are relative to documents/; also accept roots one level above it."""
        key = rel_path.replace("\\", "/").lower()
        if key in self.entries:
            return self.entries[key]
        if key.startswith("documents/"):
            return self.entries.get(key[len("documents/"):])
        return None


def load_catalog(root: Path) -> Catalog:
    """Look for documents-catalog.json in the root, then its parent (as in the seed tree)."""
    for candidate in (root / "documents-catalog.json", root.parent / "documents-catalog.json"):
        if candidate.is_file() and candidate.stat().st_size > 0:
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            entries: dict[str, CatalogEntry] = {}
            for d in data.get("documents", []):
                rel = str(d.get("path", "")).replace("\\", "/").lower()
                if rel:
                    entries[rel] = CatalogEntry(
                        d.get("group"),
                        d.get("project"),
                        d.get("category"),
                        d.get("sensitivity") or DEFAULT_SENSITIVITY,
                    )
            return Catalog(entries)
    return Catalog()


_COPY = re.compile(r"([\s_\-]+copy(\s*\d*)?|\s*\(\d+\))$", re.IGNORECASE)
_VERSION = re.compile(r"([\s_\-]+v\d+)$", re.IGNORECASE)
_DATE = re.compile(r"[\s_\-]+20\d{2}$")  # year only: policy-2025 vs policy-2026 are versions


def family_key(rel_path: str) -> str:
    """Group versions/copies of the same document: charter-v1/v2, policy-2025/2026, x / x-copy.

    Includes the parent folder so same-named files in different folders stay apart.
    """
    p = Path(rel_path.replace("\\", "/"))
    stem = p.stem.lower()
    for _ in range(3):  # peel -copy / vN / dates in any order
        stem = _COPY.sub("", stem)
        stem = _VERSION.sub("", stem)
        stem = _DATE.sub("", stem)
    parent = p.parent.as_posix().lower()
    return f"{parent}/{stem}".strip("/")
