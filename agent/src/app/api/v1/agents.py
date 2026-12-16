"""Durable agent runs: start, watch, resume, replay, branch, compare, plus the three assistants."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.registry import list_specs
from app.agents.stores import DbMeetingStore
from app.agents.meetings import compute_trends
from app.api.deps import get_db, require_token
from app.api.v1.llm import get_gateway
from app.errors import NotFoundError
from app.llm.gateway import LLMGateway
from app.schemas.agents import (
    BranchRequest,
    EmailAssist,
    MeetingAnalyze,
    PresentationCreate,
    ReplayRequest,
    RunCreate,
    RunEventRead,
    RunRead,
)
from app.services.runs import RunManager
from app.settings import get_settings

router = APIRouter(prefix="/agents", tags=["agents"], dependencies=[Depends(require_token)])

TERMINAL = {"succeeded", "partial", "failed"}


def _manager(db: AsyncSession, gateway: LLMGateway) -> RunManager:
    return RunManager(db, gateway)


def _read(run, reused: bool = False) -> RunRead:
    out = RunRead.model_validate(run)
    out.reused = reused
    return out


@router.get("/kinds")
async def kinds() -> list[dict[str, object]]:
    return [{"kind": s.kind, "description": s.description, "patchable": list(s.patchable)} for s in list_specs()]


# -- generic runs -------------------------------------------------------------------------------


@router.post("/runs", response_model=RunRead)
async def start_run(body: RunCreate, db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway)) -> RunRead:
    run, reused = await _manager(db, gateway).start(body.kind, body.input, wait=body.wait, force=body.force)
    return _read(run, reused)


@router.get("/runs", response_model=list[RunRead])
async def list_runs(
    kind: str | None = None, limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway),
) -> list[RunRead]:
    return [_read(r) for r in await _manager(db, gateway).list_runs(kind=kind, limit=limit)]


@router.get("/compare")
async def compare_runs(
    a: str, b: str, db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway)
) -> dict:
    return await _manager(db, gateway).compare(a, b)


@router.get("/runs/{run_id}", response_model=RunRead)
async def get_run(run_id: str, db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway)) -> RunRead:
    return _read(await _manager(db, gateway).get(run_id))


@router.get("/runs/{run_id}/events", response_model=list[RunEventRead])
async def run_events(
    run_id: str, after: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway),
) -> list[RunEventRead]:
    mgr = _manager(db, gateway)
    await mgr.get(run_id)
    return [RunEventRead.model_validate(e) for e in await mgr.events(run_id, after)]


@router.get("/runs/{run_id}/stream")
async def run_stream(
    run_id: str, request: Request, after: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway),
) -> StreamingResponse:
    """Progress feed as server-sent events. Reads the saved events, so it works even when the run
    is executing in the worker process (or finished before you connected)."""
    from app.db.session import session_scope

    await _manager(db, gateway).get(run_id)

    async def feed():
        seq = after
        while True:
            if await request.is_disconnected():
                return
            async with session_scope() as session:
                mgr = RunManager(session, gateway)
                for e in await mgr.events(run_id, seq):
                    seq = e.seq
                    yield f"id: {e.seq}\nevent: {e.event}\ndata: {json.dumps(e.payload, default=str)}\n\n"
                status = (await mgr.get(run_id)).status
            if status in TERMINAL:
                yield f"event: end\ndata: {json.dumps({'status': status})}\n\n"
                return
            await asyncio.sleep(0.5)

    return StreamingResponse(feed(), media_type="text/event-stream")


@router.get("/runs/{run_id}/state")
async def run_state(run_id: str, db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway)) -> dict:
    """Where the run is now: the saved values and which step is next."""
    return await _manager(db, gateway).state(run_id)


@router.get("/runs/{run_id}/history")
async def run_history(run_id: str, db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway)) -> list[dict]:
    """Every saved step. Use a checkpoint_id with /replay or /branch."""
    return await _manager(db, gateway).history(run_id)


@router.post("/runs/{run_id}/resume", response_model=RunRead)
async def resume_run(run_id: str, wait: bool = True, db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway)) -> RunRead:
    return _read(await _manager(db, gateway).resume(run_id, wait=wait))


@router.post("/runs/{run_id}/cancel", response_model=RunRead)
async def cancel_run(run_id: str, db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway)) -> RunRead:
    return _read(await _manager(db, gateway).cancel(run_id))


@router.post("/runs/{run_id}/replay", response_model=RunRead)
async def replay_run(run_id: str, body: ReplayRequest, db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway)) -> RunRead:
    """Run again from a saved step with nothing changed (a new run; the original is untouched)."""
    return _read(await _manager(db, gateway).replay(run_id, body.checkpoint_id, wait=body.wait))


@router.post("/runs/{run_id}/branch", response_model=RunRead)
async def branch_run(run_id: str, body: BranchRequest, db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway)) -> RunRead:
    """Run again from a saved step with one allowed change (for example a different template)."""
    return _read(await _manager(db, gateway).branch(run_id, body.checkpoint_id, body.patch, wait=body.wait))


# -- meetings -----------------------------------------------------------------------------------


@router.post("/meetings/analyze", response_model=RunRead)
async def analyze_meeting(body: MeetingAnalyze, db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway)) -> RunRead:
    data = body.model_dump(exclude={"wait", "force"}, exclude_none=True)
    run, reused = await _manager(db, gateway).start("meeting", data, wait=body.wait, force=body.force)
    return _read(run, reused)


@router.get("/meetings")
async def list_meetings(limit: int = Query(default=50, ge=1, le=200), db: AsyncSession = Depends(get_db)) -> list[dict]:
    return await DbMeetingStore(db).list_meetings(limit)


@router.get("/meetings/commitments")
async def list_commitments(status: str | None = Query(default=None, pattern="^(open|closed)$"), db: AsyncSession = Depends(get_db)) -> list[dict]:
    return await DbMeetingStore(db).list_commitments(status)


@router.post("/meetings/commitments/{commitment_id}/close")
async def close_commitment(commitment_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    return await DbMeetingStore(db).close_commitment(commitment_id)


@router.get("/meetings/trends")
async def meeting_trends(series: str = "", db: AsyncSession = Depends(get_db)) -> dict:
    store = DbMeetingStore(db)
    return compute_trends(await store.recent_meetings(series, 12), await store.all_commitments(), None)


# -- presentations ------------------------------------------------------------------------------


@router.post("/presentations", response_model=RunRead)
async def create_presentation(body: PresentationCreate, db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway)) -> RunRead:
    data = body.model_dump(exclude={"wait"}, exclude_none=True)
    run, reused = await _manager(db, gateway).start("presentation", data, wait=body.wait)
    return _read(run, reused)


@router.get("/presentations/{run_id}/html")
async def presentation_html(run_id: str, db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway)) -> FileResponse:
    run = await _manager(db, gateway).get(run_id)
    artifact = (run.result or {}).get("artifact") if run.kind == "presentation" else None
    if not artifact:
        raise NotFoundError("This run has no presentation file (yet).")
    root = (Path(get_settings().data_dir) / "artifacts").resolve()
    path = Path(artifact["path"]).resolve()
    if root not in path.parents or not path.is_file():  # only ever serve files we wrote
        raise NotFoundError("Presentation file not found.")
    return FileResponse(path, media_type="text/html", headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:"})


# -- email --------------------------------------------------------------------------------------


@router.post("/email/assist", response_model=RunRead)
async def assist_email(body: EmailAssist, db: AsyncSession = Depends(get_db), gateway: LLMGateway = Depends(get_gateway)) -> RunRead:
    data = body.model_dump(exclude={"wait"}, exclude_none=True)
    run, reused = await _manager(db, gateway).start("email", data, wait=body.wait)
    return _read(run, reused)
