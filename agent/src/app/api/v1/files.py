from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import require_token
from app.services.files import FileService

router = APIRouter(prefix="/files", tags=["files"], dependencies=[Depends(require_token)])


class FileReadRequest(BaseModel):
    path: str


class FileWriteRequest(BaseModel):
    path: str
    content: str = ""


class FileListRequest(BaseModel):
    path: str


@router.post("/read")
async def read_file(body: FileReadRequest) -> dict:
    text = FileService().read_text(body.path)
    return {"path": body.path, "content": text}


@router.post("/write")
async def write_file(body: FileWriteRequest) -> dict:
    path = FileService().write_text(body.path, body.content)
    return {"path": str(path)}


@router.post("/list")
async def list_files(body: FileListRequest) -> dict:
    names = FileService().list_dir(body.path)
    return {"path": body.path, "entries": names}
