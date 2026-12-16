from __future__ import annotations

from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import UploadSession
from app.errors import ConflictError, NotFoundError, ValidationAppError
from app.paths import get_path_layout
from app.services.jobs import JobService
from app.settings import get_settings


class UploadService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _dir(self, upload_id: str) -> Path:
        root = get_path_layout().root / "uploads" / upload_id
        root.mkdir(parents=True, exist_ok=True)
        return root

    async def create(
        self,
        *,
        filename: str,
        total_bytes: int,
        content_type: str = "application/octet-stream",
    ) -> UploadSession:
        settings = get_settings()
        if total_bytes <= 0 or total_bytes > settings.upload_max_bytes:
            raise ValidationAppError(
                f"total_bytes must be 1..{settings.upload_max_bytes}"
            )
        # basic content-type allowlist
        allowed_prefix = ("text/", "application/json", "application/pdf", "image/", "application/octet-stream")
        if not any(content_type.startswith(p) or content_type == p for p in allowed_prefix):
            raise ValidationAppError(f"content_type not allowed: {content_type}")

        upload = UploadSession(
            filename=filename,
            content_type=content_type,
            total_bytes=total_bytes,
            chunk_size=settings.upload_chunk_bytes,
            status="open",
        )
        self.session.add(upload)
        await self.session.flush()
        self._dir(upload.id)
        return upload

    async def get(self, upload_id: str) -> UploadSession:
        row = await self.session.get(UploadSession, upload_id)
        if row is None:
            raise NotFoundError(f"Upload not found: {upload_id}")
        return row

    async def put_chunk(
        self, upload_id: str, *, offset: int, data: bytes
    ) -> UploadSession:
        upload = await self.get(upload_id)
        if upload.status != "open":
            raise ConflictError(f"Upload {upload_id} is {upload.status}")
        if offset != upload.received_bytes:
            raise ConflictError(
                f"Expected offset {upload.received_bytes}, got {offset}"
            )
        if upload.received_bytes + len(data) > upload.total_bytes:
            raise ValidationAppError("chunk exceeds total_bytes")

        chunk_path = self._dir(upload_id) / f"chunk_{offset:012d}"
        chunk_path.write_bytes(data)
        upload.received_bytes += len(data)
        await self.session.flush()
        return upload

    async def complete(self, upload_id: str, *, enqueue_import: bool = True) -> UploadSession:
        upload = await self.get(upload_id)
        if upload.status != "open":
            raise ConflictError(f"Upload {upload_id} is {upload.status}")
        if upload.received_bytes != upload.total_bytes:
            raise ConflictError(
                f"Incomplete upload: {upload.received_bytes}/{upload.total_bytes}"
            )

        parts_dir = self._dir(upload_id)
        assembled = parts_dir / "assembled.bin"
        with assembled.open("wb") as out:
            for part in sorted(parts_dir.glob("chunk_*")):
                out.write(part.read_bytes())

        upload.assembled_path = str(assembled)
        upload.status = "assembled"
        await self.session.flush()

        if enqueue_import:
            job = await JobService(self.session).enqueue(
                kind="import_upload",
                payload={
                    "upload_id": upload.id,
                    "path": str(assembled),
                    "filename": upload.filename,
                    "bytes": upload.total_bytes,
                    "content_type": upload.content_type,
                },
            )
            upload.import_job_id = job.id
            upload.status = "importing"
            await self.session.flush()
        return upload
