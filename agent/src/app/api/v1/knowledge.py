from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_token
from app.schemas.knowledge import (
    DocumentRead,
    IndexRequest,
    IndexResponse,
    IndexStateRead,
    QualityRunRead,
    SearchRequest,
)
from app.services.knowledge import KnowledgeService

router = APIRouter(prefix="/knowledge", tags=["knowledge"], dependencies=[Depends(require_token)])


@router.post("/index", response_model=IndexResponse, status_code=202)
async def start_index(body: IndexRequest, db: AsyncSession = Depends(get_db)) -> IndexResponse:
    """Queue an index/repair/rebuild job. Poll /v1/jobs/{id} or /v1/knowledge/status."""
    job_id, root = await KnowledgeService(db).enqueue_index(body.path, mode=body.mode, force=body.force)
    return IndexResponse(job_id=job_id, root=root, mode=body.mode)


@router.get("/status", response_model=list[IndexStateRead])
async def index_status(db: AsyncSession = Depends(get_db)) -> list[IndexStateRead]:
    return [IndexStateRead.model_validate(s) for s in await KnowledgeService(db).index_states()]


@router.get("/documents", response_model=list[DocumentRead])
async def list_documents(
    status: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> list[DocumentRead]:
    rows = await KnowledgeService(db).list_documents(status=status, limit=limit, offset=offset)
    return [DocumentRead.model_validate(r) for r in rows]


@router.get("/documents/{document_id}", response_model=DocumentRead)
async def get_document(document_id: str, db: AsyncSession = Depends(get_db)) -> DocumentRead:
    return DocumentRead.model_validate(await KnowledgeService(db).get_document(document_id))


@router.post("/search")
async def search(body: SearchRequest, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    result = await KnowledgeService(db).search(
        body.query, top_k=body.top_k, max_sensitivity=body.max_sensitivity
    )
    return result.as_dict()


@router.post("/quality/run", response_model=QualityRunRead)
async def run_quality(db: AsyncSession = Depends(get_db)) -> QualityRunRead:
    return QualityRunRead.model_validate(await KnowledgeService(db).run_quality())


@router.get("/quality", response_model=list[QualityRunRead])
async def quality_history(
    limit: int = Query(default=20, ge=1, le=200), db: AsyncSession = Depends(get_db)
) -> list[QualityRunRead]:
    return [QualityRunRead.model_validate(r) for r in await KnowledgeService(db).quality_history(limit)]
