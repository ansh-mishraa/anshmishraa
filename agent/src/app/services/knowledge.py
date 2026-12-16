from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Document, IndexState, QualityRun
from app.errors import NotFoundError
from app.knowledge.boundary import resolve_root
from app.knowledge.quality import QualityService
from app.knowledge.retrieval import RetrievalResult, Retriever
from app.services.jobs import JobService

logger = logging.getLogger(__name__)


class KnowledgeService:
    """Thin business layer used by the API: enqueue index jobs, browse, search, score quality."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def enqueue_index(self, path: str, *, mode: str = "index", force: bool = False) -> tuple[str, str]:
        try:
            root = resolve_root(path)  # boundary check happens before anything is queued
            job = await JobService(self.session).enqueue(
                kind="index_folder", payload={"root": str(root), "mode": mode, "force": force}
            )
        except Exception as exc:
            logger.error("enqueue index failed", extra={"path": path, "mode": mode, "error": str(exc)})
            raise
        return job.id, str(root)

    async def list_documents(
        self, *, status: str | None = None, limit: int = 100, offset: int = 0
    ) -> list[Document]:
        stmt = select(Document).order_by(Document.rel_path).limit(min(limit, 500)).offset(offset)
        if status:
            stmt = stmt.where(Document.status == status)
        return list(await self.session.scalars(stmt))

    async def get_document(self, document_id: str) -> Document:
        doc = await self.session.get(Document, document_id)
        if doc is None:
            raise NotFoundError(f"Document not found: {document_id}")
        return doc

    async def index_states(self) -> list[IndexState]:
        return list(await self.session.scalars(select(IndexState).order_by(IndexState.root)))

    async def search(
        self, query: str, *, top_k: int | None = None, max_sensitivity: str | None = None
    ) -> RetrievalResult:
        return await Retriever(self.session).search(query, top_k=top_k, max_sensitivity=max_sensitivity)

    async def run_quality(self) -> QualityRun:
        return await QualityService(self.session).run()

    async def quality_history(self, limit: int = 20) -> list[QualityRun]:
        return await QualityService(self.session).history(limit)
