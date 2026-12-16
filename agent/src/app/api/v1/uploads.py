from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_token
from app.schemas.job import UploadCreate, UploadRead
from app.services.uploads import UploadService

router = APIRouter(prefix="/uploads", tags=["uploads"], dependencies=[Depends(require_token)])


@router.post("", response_model=UploadRead)
async def create_upload(body: UploadCreate, db: AsyncSession = Depends(get_db)) -> UploadRead:
    row = await UploadService(db).create(
        filename=body.filename,
        total_bytes=body.total_bytes,
        content_type=body.content_type,
    )
    return UploadRead.model_validate(row)


@router.get("/{upload_id}", response_model=UploadRead)
async def get_upload(upload_id: str, db: AsyncSession = Depends(get_db)) -> UploadRead:
    row = await UploadService(db).get(upload_id)
    return UploadRead.model_validate(row)


@router.put("/{upload_id}/chunk", response_model=UploadRead)
async def put_chunk(
    upload_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    x_upload_offset: int = Header(..., alias="X-Upload-Offset"),
) -> UploadRead:
    data = await request.body()
    row = await UploadService(db).put_chunk(upload_id, offset=x_upload_offset, data=data)
    return UploadRead.model_validate(row)


@router.post("/{upload_id}/complete", response_model=UploadRead)
async def complete_upload(
    upload_id: str, db: AsyncSession = Depends(get_db)
) -> UploadRead:
    row = await UploadService(db).complete(upload_id, enqueue_import=True)
    return UploadRead.model_validate(row)
