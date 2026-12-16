from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.base import Base


async def create_schema(conn: AsyncConnection) -> None:
    """create_all needs the pgvector type, so make sure the extension exists first."""
    await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    await conn.run_sync(Base.metadata.create_all)
