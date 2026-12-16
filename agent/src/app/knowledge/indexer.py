"""Folder indexer: incremental, crash-safe (one commit per file), resumable, cancellable.

Crash safety: each file is replaced inside ONE transaction (delete old chunks -> insert new
chunks + embeddings -> update document row). A crash leaves either the old version or the new
version of a file, never half of one, so a rerun never duplicates or poisons anything.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Chunk, Document, IndexState
from app.knowledge.boundary import denied_dir_names, resolve_root
from app.knowledge.catalog import DEFAULT_SENSITIVITY, Catalog, family_key, load_catalog
from app.knowledge.chunking import chunk_text
from app.knowledge.embeddings import Embedder, get_embedder, to_pg_vector
from app.knowledge.loaders import SUPPORTED, UnsupportedFormat, load_document
from app.observability import get_observability
from app.settings import get_settings

logger = logging.getLogger(__name__)

ProgressFn = Callable[[dict], Awaitable[None]]
CancelFn = Callable[[], Awaitable[bool]]

EMBED_BATCH = 32


@dataclass
class IndexReport:
    root: str
    total: int = 0
    indexed: int = 0
    unchanged: int = 0
    failed: int = 0
    empty: int = 0
    unsupported: int = 0
    pruned: int = 0
    chunks_embedded: int = 0
    embedder: str = ""
    cancelled: bool = False
    errors: list[dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def discover_files(root: Path) -> tuple[list[Path], list[Path]]:
    """Walk `root`; skip denied/hidden dirs. Returns (supported files, unsupported files)."""
    denied = denied_dir_names()
    supported: list[Path] = []
    unsupported: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in denied and not d.startswith("."))
        for name in sorted(filenames):
            if name.startswith(".") or name == "documents-catalog.json":
                continue
            p = Path(dirpath) / name
            if p.suffix.lower() in SUPPORTED:
                supported.append(p)
            else:
                unsupported.append(p)
    return supported, unsupported


def _title_for(text_: str, path: Path) -> str:
    for line in text_.splitlines():
        s = line.strip()
        if s.startswith("#"):
            return s.lstrip("#").strip()[:300]
        if s and not s.startswith("["):
            break
    return path.stem.replace("-", " ").replace("_", " ")[:300]


class KnowledgeIndexer:
    def __init__(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        embedder: Embedder | None = None,
    ) -> None:
        self.factory = factory
        self.embedder = embedder or get_embedder()
        self._embedded = 0  # chunks embedded during the current run

    # -- public ---------------------------------------------------------

    async def index(
        self,
        root_path: str | Path,
        *,
        force: bool = False,
        job_id: str | None = None,
        on_progress: ProgressFn | None = None,
        should_cancel: CancelFn | None = None,
    ) -> IndexReport:
        root = resolve_root(root_path)
        report = IndexReport(root=str(root), embedder=self.embedder.name)
        self._embedded = 0
        catalog = load_catalog(root)
        files, unsupported_files = discover_files(root)
        report.total = len(files)
        report.unsupported = len(unsupported_files)
        # Visible to the user (GET /knowledge/documents?status=unsupported) instead of vanishing.
        for path in unsupported_files:
            await self._record_status(path, root, catalog, "unsupported", f"Unsupported format: {path.suffix or '(none)'}")

        async with self.factory() as session:
            state = await self._state(session, root)
            if state.embedder and state.embedder != self.embedder.name:
                force = True  # different embedding model => old vectors are incomparable
            state.status = "running"
            state.files_total = len(files)
            state.files_done = 0
            state.files_failed = 0
            state.last_job_id = job_id
            state.last_error = None
            state.embedder = self.embedder.name
            await session.commit()

        for i, path in enumerate(files, 1):
            if should_cancel and await should_cancel():
                report.cancelled = True
                break
            try:
                outcome = await self._index_file(root, path, catalog, force=force, state_progress=(i, len(files)))
            except FileNotFoundError:
                outcome = "unchanged"  # moved/deleted while we were working; pruned below
            except Exception as exc:  # noqa: BLE001 - one bad file never kills the run
                outcome = "failed"
                report.errors.append({"path": str(path), "error": f"{type(exc).__name__}: {exc}"})
                logger.error("index file failed", extra={"path": str(path), "error": str(exc)})
                await self._record_failure(path, root, catalog, str(exc))
            self._count(report, outcome)
            if on_progress:
                snapshot = report.as_dict()
                snapshot["errors"] = report.errors[-5:]  # keep progress payloads small
                await on_progress(
                    {"pct": int(i / max(1, len(files)) * 100), "stage": "indexing", "path": str(path), **snapshot}
                )

        report.chunks_embedded = self._embedded
        if not report.cancelled:
            present = {str(p.resolve()) for p in [*files, *unsupported_files] if p.exists()}
            report.pruned = await self._prune(root, present)

        async with self.factory() as session:
            state = await self._state(session, root)
            state.status = "cancelled" if report.cancelled else "idle"
            state.files_failed = report.failed
            if report.errors:
                state.last_error = report.errors[-1]["error"][:1000]
            await session.commit()

        # Local embeddings are free, but they are still recorded (cost=0.0) so the usage view is
        # complete and a paid embedding backend could be dropped in without changing callers.
        get_observability().record(
            "knowledge.index",
            cost=0.0,
            measures={k: v for k, v in report.as_dict().items() if isinstance(v, (int, str, bool))}
        )
        return report

    async def repair(self, root_path: str | Path, **kwargs) -> IndexReport:
        """Re-process failed/pending docs, docs with missing embeddings, prune stale rows."""
        root = resolve_root(root_path)
        async with self.factory() as session:
            bad = await session.scalars(
                select(Document.id).where(
                    Document.root == str(root),
                    Document.status.notin_(["indexed", "empty", "unsupported"])
                    | (Document.chunk_count != select(func.count(Chunk.id)).where(Chunk.document_id == Document.id).scalar_subquery()),
                )
            )
            bad_ids = list(bad)
            if bad_ids:
                # Clearing the hash makes the incremental check treat them as changed.
                await session.execute(update(Document).where(Document.id.in_(bad_ids)).values(sha256="", mtime=0.0))
            await session.commit()
        report = await self.index(root, **kwargs)
        return report

    async def rebuild(self, root_path: str | Path, **kwargs) -> IndexReport:
        """Drop everything under the root and re-index from scratch."""
        root = resolve_root(root_path)
        async with self.factory() as session:
            await session.execute(delete(Document).where(Document.root == str(root)))
            await session.commit()
        return await self.index(root, force=True, **kwargs)

    # -- internals ------------------------------------------------------

    @staticmethod
    def _count(report: IndexReport, outcome: str) -> None:
        if outcome == "indexed":
            report.indexed += 1
        elif outcome == "unchanged":
            report.unchanged += 1
        elif outcome == "empty":
            report.empty += 1
        elif outcome == "unsupported":
            report.unsupported += 1
        else:
            report.failed += 1

    async def _state(self, session: AsyncSession, root: Path) -> IndexState:
        state = await session.scalar(select(IndexState).where(IndexState.root == str(root)))
        if state is None:
            state = IndexState(root=str(root), status="idle", embedder=self.embedder.name)
            session.add(state)
            await session.flush()
        return state

    def _meta(self, root: Path, path: Path, catalog: Catalog) -> dict:
        rel = path.relative_to(root).as_posix()
        entry = catalog.lookup(rel)
        return {
            "path": str(path.resolve()),
            "root": str(root),
            "rel_path": rel,
            "family_key": family_key(rel),
            "group_name": entry.group if entry else None,
            "project": entry.project if entry else None,
            "category": entry.category if entry else None,
            "sensitivity": entry.sensitivity if entry else DEFAULT_SENSITIVITY,
        }

    async def _record_failure(self, path: Path, root: Path, catalog: Catalog, error: str) -> None:
        await self._record_status(path, root, catalog, "failed", error)

    async def _record_status(self, path: Path, root: Path, catalog: Catalog, status: str, error: str) -> None:
        """Keep a row for files we could not use, so the user can see what and why."""
        async with self.factory() as session:
            doc = await session.scalar(select(Document).where(Document.path == str(path.resolve())))
            meta = self._meta(root, path, catalog)
            if doc is None:
                doc = Document(**meta, title=path.stem, status=status, error=error[:2000])
                session.add(doc)
            else:
                doc.status = status
                doc.error = error[:2000]
                await session.execute(delete(Chunk).where(Chunk.document_id == doc.id))
                doc.chunk_count = 0
            await session.commit()

    async def _index_file(
        self, root: Path, path: Path, catalog: Catalog, *, force: bool, state_progress: tuple[int, int]
    ) -> str:
        meta = self._meta(root, path, catalog)
        stat = path.stat()

        async with self.factory() as session:
            doc = await session.scalar(select(Document).where(Document.path == meta["path"]))
            if (
                doc is not None
                and not force
                and doc.status in {"indexed", "empty"}
                and doc.size_bytes == stat.st_size
                and abs(doc.mtime - stat.st_mtime) < 1e-6
            ):
                return "unchanged"

        digest = await asyncio.to_thread(_sha256, path)
        if doc is not None and not force and doc.status in {"indexed", "empty"} and doc.sha256 == digest:
            async with self.factory() as session:  # touched but identical content: refresh mtime only
                await session.execute(
                    update(Document).where(Document.id == doc.id).values(mtime=stat.st_mtime, size_bytes=stat.st_size)
                )
                await session.commit()
            return "unchanged"

        try:
            loaded = await asyncio.to_thread(load_document, path)
        except UnsupportedFormat:
            return "unsupported"
        # LoaderError (damaged file) propagates: index() records it as a failed document.

        title = _title_for(loaded.text, path)
        settings = get_settings()
        chunks = chunk_text(loaded.text, size=settings.rag_chunk_chars, overlap=settings.rag_chunk_overlap)

        vectors: list[list[float]] = []
        for start in range(0, len(chunks), EMBED_BATCH):
            batch = [c.text for c in chunks[start : start + EMBED_BATCH]]
            vectors.extend(await asyncio.to_thread(self.embedder.embed, batch))
        self._embedded += len(vectors)

        async with self.factory() as session:
            async with session.begin():
                doc = await session.scalar(
                    select(Document).where(Document.path == meta["path"]).with_for_update()
                )
                if doc is None:
                    doc = Document(**meta)
                    session.add(doc)
                    await session.flush()
                else:
                    for k, v in meta.items():
                        setattr(doc, k, v)
                    await session.execute(delete(Chunk).where(Chunk.document_id == doc.id))
                    await session.flush()

                doc.title = title
                doc.kind = loaded.kind
                doc.sha256 = digest
                doc.size_bytes = stat.st_size
                doc.mtime = stat.st_mtime
                # no text (empty file, scanned/image-only PDF): keep the row and say why
                doc.error = None if chunks else "No extractable text (empty or scanned/image-only)"
                doc.indexed_at = _utcnow()
                doc.chunk_count = len(chunks)
                doc.status = "indexed" if chunks else "empty"

                if chunks:
                    rows = [Chunk(document_id=doc.id, ordinal=c.ordinal, section=c.section[:300], text=c.text) for c in chunks]
                    session.add_all(rows)
                    await session.flush()
                    await session.execute(
                        text("UPDATE chunks SET search_vector = to_tsvector('english', text) WHERE document_id = :d"),
                        {"d": doc.id},
                    )
                    await session.execute(
                        text(
                            "INSERT INTO chunk_embeddings (chunk_id, model, dim, embedding) "
                            "VALUES (:cid, :model, :dim, CAST(CAST(:emb AS text) AS vector))"
                        ),
                        [
                            {"cid": r.id, "model": self.embedder.name, "dim": self.embedder.dim, "emb": to_pg_vector(v)}
                            for r, v in zip(rows, vectors, strict=True)
                        ],
                    )

                state = await self._state(session, root)
                state.files_done = state_progress[0]
                state.last_path = meta["path"]
        return "indexed" if chunks else "empty"

    async def _prune(self, root: Path, present: set[str]) -> int:
        """Remove documents whose file is gone (or now denied) so deleted files stop answering."""
        async with self.factory() as session:
            rows = await session.execute(select(Document.id, Document.path).where(Document.root == str(root)))
            gone = [doc_id for doc_id, p in rows if p not in present]
            if gone:
                await session.execute(delete(Document).where(Document.id.in_(gone)))
            await session.commit()
            return len(gone)
