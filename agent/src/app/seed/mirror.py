from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from app.paths import PathLayout, get_path_layout
from app.seed.discover import SeedFile


def seed_mirror_root(layout: PathLayout | None = None) -> Path:
    layout = layout or get_path_layout()
    target = layout.root / "seed"
    target.mkdir(parents=True, exist_ok=True)
    return target


def mirror_file(seed_file: SeedFile, mirror_root: Path) -> Path:
    dest = mirror_root / seed_file.rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(seed_file.abs_path, dest)
    return dest


def mirror_all(files: list[SeedFile], layout: PathLayout | None = None) -> dict[str, Any]:
    mirror_root = seed_mirror_root(layout)
    copied: list[str] = []
    skipped_empty: list[str] = []
    for f in files:
        if f.bytes == 0:
            skipped_empty.append(f.rel)
            continue
        mirror_file(f, mirror_root)
        copied.append(f.rel)
    return {
        "mirror_root": str(mirror_root),
        "copied": len(copied),
        "skipped_empty": skipped_empty,
    }


def write_manifest(
    *,
    seed_root: Path,
    files: list[SeedFile],
    db_stats: dict[str, int],
    mirror_stats: dict[str, Any],
    layout: PathLayout | None = None,
) -> Path:
    layout = layout or get_path_layout()
    mirror_root = seed_mirror_root(layout)
    path = mirror_root / "seed_manifest.json"
    payload = {
        "seed_root": str(seed_root.resolve()),
        "mirror_root": str(mirror_root),
        "db": db_stats,
        "mirror": mirror_stats,
        "files": [f.to_dict() for f in files],
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path
