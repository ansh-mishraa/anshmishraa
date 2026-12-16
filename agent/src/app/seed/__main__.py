from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from app.db.session import reset_engine, session_scope
from app.seed.loaders import inspect_seed, load_all
from app.settings import get_settings


def _default_seed_path() -> Path:
    for candidate in (Path("seed-data"), Path("seed-data copy")):
        if candidate.exists():
            return candidate
    return Path("seed-data")


async def _run_load(path: Path, *, reset: bool, mirror: bool) -> None:
    _ = get_settings().database_url
    reset_engine()
    async with session_scope() as session:
        stats = await load_all(session, path, reset=reset, mirror=mirror)
    print(json.dumps(stats, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Seed EVERY file under the seed folder: structured rows → Postgres, "
            "all non-empty files → DATA_DIR/seed (+ manifest)."
        )
    )
    parser.add_argument("command", choices=["inspect", "load"])
    parser.add_argument("--path", type=Path, default=None)
    parser.add_argument("--no-reset", action="store_true")
    parser.add_argument(
        "--no-mirror",
        action="store_true",
        help="Skip copying files into DATA_DIR/seed",
    )
    args = parser.parse_args()
    path = args.path or _default_seed_path()

    if not path.exists():
        raise SystemExit(f"Seed path not found: {path.resolve()}")

    if args.command == "inspect":
        print(json.dumps(inspect_seed(path), indent=2))
        return

    asyncio.run(
        _run_load(path, reset=not args.no_reset, mirror=not args.no_mirror)
    )


if __name__ == "__main__":
    main()
