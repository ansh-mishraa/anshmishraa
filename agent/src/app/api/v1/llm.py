from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_token
from app.assistants import ASSISTANTS
from app.assistants.kinds import PersonalisedAssistant
from app.llm.gateway import LLMGateway, check_default_model_change
from app.llm.ledger import DbLedger
from app.llm.registry import get_registry
from app.schemas.llm import (
    ChatRequest,
    ChatResponse,
    DefaultModelResult,
    DefaultModelUpdate,
    ModelRead,
    UsageRead,
    UsageSummary,
)
from app.settings import get_settings, get_settings_manager

router = APIRouter(tags=["llm"], dependencies=[Depends(require_token)])


async def get_gateway(db: AsyncSession = Depends(get_db)) -> LLMGateway:
    return LLMGateway(ledger=DbLedger(db))


@router.get("/llm/models", response_model=list[ModelRead])
async def list_models() -> list[ModelRead]:
    settings = get_settings()
    return [
        ModelRead(
            **m.to_dict(),
            is_default=m.model_id == settings.default_model,
            is_fallback=m.model_id == settings.fallback_model,
        )
        for m in get_registry().list()
    ]


@router.put("/llm/default", response_model=DefaultModelResult)
async def set_default_model(body: DefaultModelUpdate) -> DefaultModelResult:
    manager = get_settings_manager()
    check = check_default_model_change(
        get_registry(), current=manager.settings.default_model, new=body.model_id
    )
    if not check.allowed:
        raise HTTPException(status_code=409, detail=check.reason)
    manager.apply_runtime_overrides({"default_model": body.model_id})
    return DefaultModelResult(default_model=body.model_id, warnings=check.warnings)


@router.get("/llm/usage", response_model=UsageSummary)
async def usage(db: AsyncSession = Depends(get_db)) -> UsageSummary:
    ledger = DbLedger(db)
    return UsageSummary(
        total_cost_usd=await ledger.total_cost(),
        recent=[UsageRead.model_validate(r) for r in await ledger.recent(50)],
    )


@router.post("/assistants/{kind}/chat", response_model=ChatResponse)
async def assistant_chat(
    kind: str,
    body: ChatRequest,
    db: AsyncSession = Depends(get_db),
    gateway: LLMGateway = Depends(get_gateway),
) -> ChatResponse:
    cls = ASSISTANTS.get(kind)
    if cls is None:
        raise HTTPException(status_code=404, detail=f"Unknown assistant: {kind}")
    if cls is PersonalisedAssistant:
        assistant = PersonalisedAssistant(db, gateway, persona_id=body.persona_id)
    else:
        assistant = cls(db, gateway)
    reply = await assistant.chat(body.message, conversation_id=body.conversation_id)
    return ChatResponse(
        conversation_id=reply.conversation_id,
        reply=reply.text,
        model_id=reply.model_id,
        cost_usd=reply.cost_usd,
        tool_calls=reply.tool_calls,
    )
