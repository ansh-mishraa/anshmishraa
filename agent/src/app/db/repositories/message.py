from __future__ import annotations

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Message


class MessageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, *, conversation_id: str, role: str, content: str) -> Message:
        msg = Message(conversation_id=conversation_id, role=role, content=content)
        self.session.add(msg)
        await self.session.flush()
        await self.session.execute(
            text(
                """
                UPDATE messages
                SET search_vector = to_tsvector('english', coalesce(content, ''))
                WHERE id = :id
                """
            ),
            {"id": msg.id},
        )
        await self.session.refresh(msg)
        return msg

    async def search(self, query: str, *, limit: int = 20) -> list[Message]:
        ts_query = func.plainto_tsquery("english", query)
        result = await self.session.scalars(
            select(Message)
            .where(Message.search_vector.op("@@")(ts_query))
            .order_by(func.ts_rank_cd(Message.search_vector, ts_query).desc())
            .limit(limit)
        )
        return list(result)
