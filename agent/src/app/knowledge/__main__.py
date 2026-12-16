"""CLI: python -m app.knowledge {index|repair|rebuild|quality} [PATH] [--force]

Runs in the foreground (no worker needed). The API/worker path (POST /v1/knowledge/index) uses
the same indexer.
"""

from __future__ import annotations

import argparse
import asyncio
import json

from app.db.session import get_session_factory
from app.knowledge.indexer import KnowledgeIndexer
from app.knowledge.quality import QualityService
from app.logging_config import configure_logging
from app.settings import get_settings


async def _run(args: argparse.Namespace) -> dict:
    factory = get_session_factory()
    if args.command == "quality":
        async with factory() as session:
            run = await QualityService(session).run()
            await session.commit()
            return {"score": run.score, "passed": run.passed, "total": run.total, **run.details}

    async def progress(p: dict) -> None:
        print(f"[{p['pct']:3d}%] {p['path']}")

    indexer = KnowledgeIndexer(factory)
    if args.command == "repair":
        report = await indexer.repair(args.path, on_progress=progress)
    elif args.command == "rebuild":
        report = await indexer.rebuild(args.path, on_progress=progress)
    else:
        report = await indexer.index(args.path, force=args.force, on_progress=progress)
    return report.as_dict()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.knowledge")
    parser.add_argument("command", choices=["index", "repair", "rebuild", "quality"])
    parser.add_argument("path", nargs="?", help="folder under WORKSPACE_ROOTS (not needed for quality)")
    parser.add_argument("--force", action="store_true", help="re-embed even unchanged files")
    args = parser.parse_args()
    if args.command != "quality" and not args.path:
        parser.error("PATH is required")
    configure_logging(get_settings())
    print(json.dumps(asyncio.run(_run(args)), indent=2, default=str))


if __name__ == "__main__":
    main()
