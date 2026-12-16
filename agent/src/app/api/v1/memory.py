"""Long-term memory the user can see and control."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.common import AgentLLM
from app.agents.memory import MemoryService
from app.agents.stores import DbMemoryStore
from app.api.deps import get_db, require_token
from app.api.v1.llm import get_gateway
from app.errors import ValidationAppError
from app.llm.gateway import LLMGateway
from app.schemas.agents import MemoryCorrect, MemoryCreate, MemoryLearn

router = APIRouter(prefix="/memory", tags=["memory"], dependencies=[Depends(require_token)])


def _svc(db: AsyncSession) -> MemoryService:
    return MemoryService(DbMemoryStore(db))


@router.get("")
async def list_memories(status: str | None = Query(default=None, pattern="^(active|conflict|superseded|expired)$"), db: AsyncSession = Depends(get_db)) -> list[dict]:
    return await _svc(db).list(status=status)


@router.post("")
async def remember(body: MemoryCreate, db: AsyncSession = Depends(get_db)) -> dict:
    return await _svc(db).remember(
        body.key, body.value, body.statement, source={"type": "user", "ref": "memory API"},
        pinned=body.pinned, ttl_days=body.ttl_days,
    )


@router.post("/learn")
async def learn(body: MemoryLearn, db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway)) -> list[dict]:
    """Let the assistant pick out lasting facts from something you wrote."""
    return await _svc(db).learn_from_text(
        AgentLLM(gateway), body.text, source={"type": "chat", "ref": "memory API"}, explicit=body.explicit
    )


@router.post("/consolidate")
async def consolidate(db: AsyncSession = Depends(get_db)) -> dict:
    return await _svc(db).consolidate()


@router.delete("")
async def forget_everything(confirm: bool = False, db: AsyncSession = Depends(get_db)) -> dict:
    if not confirm:
        raise ValidationAppError("This deletes every memory. Repeat the call with ?confirm=true.")
    return await _svc(db).forget_all()


@router.get("/{fact_id}")
async def get_memory(fact_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    return await _svc(db).get(fact_id)


@router.get("/{fact_id}/why")
async def why(fact_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    """'Why do you believe this?' - sources, confidence now, and what changed."""
    return await _svc(db).why(fact_id)


@router.patch("/{fact_id}")
async def correct(fact_id: str, body: MemoryCorrect, db: AsyncSession = Depends(get_db)) -> dict:
    return await _svc(db).correct(fact_id, body.value, body.statement)


@router.post("/{fact_id}/pin")
async def pin(fact_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    return await _svc(db).pin(fact_id, True)


@router.post("/{fact_id}/unpin")
async def unpin(fact_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    return await _svc(db).pin(fact_id, False)


@router.post("/{fact_id}/confirm")
async def confirm(fact_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    return await _svc(db).confirm(fact_id)


@router.post("/{fact_id}/resolve")
async def resolve(fact_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    """Two memories disagree: keep this one."""
    return await _svc(db).resolve_conflict(fact_id)


@router.delete("/{fact_id}")
async def forget(fact_id: str, never_learn_again: bool = True, db: AsyncSession = Depends(get_db)) -> dict:
    return await _svc(db).forget(fact_id, never_learn_again=never_learn_again)
