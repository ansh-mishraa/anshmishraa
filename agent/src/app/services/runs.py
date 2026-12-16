"""Run manager: starts, resumes, replays, branches and compares LangGraph runs.

Every run owns one checkpoint *thread*. Steps are saved as they finish, so a restart (or a
temporary failure) resumes from the last finished step; only the failed part of a parallel step
runs again. Progress is written to `agent_run_events` (readable from any process) and also
published on the in-process progress bus.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import uuid
from contextlib import aclosing
from typing import Any, Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.checkpoint import CheckpointStore, DbCheckpointStore, DurableSaver
from app.agents.common import PERMANENT, TEMPORARY, AgentLLM, Deps, classify_failure
from app.agents.registry import get_spec
from app.db.models import AgentRun, AgentRunEvent
from app.errors import ConflictError, NotFoundError, ValidationAppError
from app.llm.gateway import LLMGateway
from app.observability import get_observability
from app.services.jobs import JobService
from app.services.progress import get_progress_bus
from app.settings import get_settings

logger = logging.getLogger(__name__)

DONE = {"succeeded", "partial", "failed"}


def idempotency_key(kind: str, identity: Any) -> str:
    raw = json.dumps([kind, identity], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def diff_results(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Side-by-side comparison of two run results, key by key."""
    out: dict[str, Any] = {}
    for key in sorted(set(a) | set(b)):
        va, vb = a.get(key), b.get(key)
        entry: dict[str, Any] = {"same": va == vb, "a": va, "b": vb}
        if va != vb:
            if isinstance(va, str) and isinstance(vb, str):
                entry["diff"] = list(
                    difflib.unified_diff(va.splitlines(), vb.splitlines(), "a", "b", lineterm="", n=0)
                )
            elif isinstance(va, list) and isinstance(vb, list):
                sa = {json.dumps(x, sort_keys=True, default=str): x for x in va}
                sb = {json.dumps(x, sort_keys=True, default=str): x for x in vb}
                entry["only_in_a"] = [v for k, v in sa.items() if k not in sb]
                entry["only_in_b"] = [v for k, v in sb.items() if k not in sa]
        out[key] = entry
    return out


# -- storage for run rows (Postgres in the app, a dict in tests) ----------------------------


class RunRepo(Protocol):
    async def get(self, run_id: str) -> AgentRun | None: ...
    async def list(self, kind: str | None, limit: int) -> list[AgentRun]: ...
    async def find_start(self, kind: str, key: str) -> AgentRun | None: ...
    async def add(self, run: AgentRun) -> None: ...
    async def commit(self) -> None: ...
    async def refresh_cancel(self, run: AgentRun) -> None: ...
    async def last_seq(self, run_id: str) -> int: ...
    async def add_event(self, run_id: str, seq: int, event: str, payload: dict[str, Any]) -> None: ...
    async def events(self, run_id: str, after_seq: int) -> list[AgentRunEvent]: ...
    async def enqueue(self, run: AgentRun) -> None: ...


class DbRunRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, run_id: str) -> AgentRun | None:
        return await self.session.get(AgentRun, run_id)

    async def list(self, kind: str | None, limit: int) -> list[AgentRun]:
        stmt = select(AgentRun).order_by(AgentRun.created_at.desc()).limit(min(limit, 200))
        if kind:
            stmt = stmt.where(AgentRun.kind == kind)
        return list(await self.session.scalars(stmt))

    async def find_start(self, kind: str, key: str) -> AgentRun | None:
        return await self.session.scalar(
            select(AgentRun)
            .where(AgentRun.kind == kind, AgentRun.idempotency_key == key, AgentRun.origin == "start")
            .order_by(AgentRun.created_at.desc())
            .limit(1)
        )

    async def add(self, run: AgentRun) -> None:
        self.session.add(run)
        await self.session.flush()

    async def commit(self) -> None:
        await self.session.commit()

    async def refresh_cancel(self, run: AgentRun) -> None:
        await self.session.refresh(run, ["cancel_requested"])

    async def last_seq(self, run_id: str) -> int:
        return int(
            await self.session.scalar(
                select(func.coalesce(func.max(AgentRunEvent.seq), 0)).where(AgentRunEvent.run_id == run_id)
            )
            or 0
        )

    async def add_event(self, run_id: str, seq: int, event: str, payload: dict[str, Any]) -> None:
        self.session.add(AgentRunEvent(run_id=run_id, seq=seq, event=event, payload=payload))

    async def events(self, run_id: str, after_seq: int) -> list[AgentRunEvent]:
        rows = await self.session.scalars(
            select(AgentRunEvent)
            .where(AgentRunEvent.run_id == run_id, AgentRunEvent.seq > after_seq)
            .order_by(AgentRunEvent.seq)
        )
        return list(rows)

    async def enqueue(self, run: AgentRun) -> None:
        job = await JobService(self.session).enqueue(kind="agent_run", payload={"run_id": run.id})
        run.job_id = job.id


class RunManager:
    def __init__(
        self,
        session: AsyncSession | None,
        gateway: LLMGateway,
        *,
        repo: RunRepo | None = None,
        checkpoint_store: CheckpointStore | None = None,
        stores: dict[str, Any] | None = None,
    ) -> None:
        self.session = session
        self.repo: RunRepo = repo or DbRunRepo(session)  # type: ignore[arg-type]
        self.gateway = gateway
        self.checkpoint_store = checkpoint_store or DbCheckpointStore()
        self._stores = stores or {}  # kind -> store override (tests)
        self._seq: dict[str, int] = {}

    # -- creating runs -----------------------------------------------------

    async def get(self, run_id: str) -> AgentRun:
        run = await self.repo.get(run_id)
        if run is None:
            raise NotFoundError(f"Run not found: {run_id}")
        return run

    async def list_runs(self, *, kind: str | None = None, limit: int = 50) -> list[AgentRun]:
        return await self.repo.list(kind, limit)

    @staticmethod
    def _new_run(kind: str, data: dict[str, Any], **extra: Any) -> AgentRun:
        run_id = uuid.uuid4().hex
        fields: dict[str, Any] = dict(
            id=run_id, kind=kind, status="queued", thread_id=run_id, origin="start", attempts=0,
            cost_usd=0.0, cancel_requested=False, input=data, version=1,
        )
        fields.update(extra)
        return AgentRun(**fields)

    async def create(
        self, kind: str, data: dict[str, Any], *, force: bool = False
    ) -> tuple[AgentRun, bool]:
        """Returns (run, reused). The same job submitted again returns the first run, not a new one."""
        spec = get_spec(kind)
        normalized = spec.normalize_input(data)
        key = idempotency_key(kind, spec.identity(normalized))
        if not force:
            existing = await self.repo.find_start(kind, key)
            if existing is not None:
                return existing, True
        run = self._new_run(kind, normalized, idempotency_key=key)
        await self.repo.add(run)
        return run, False

    async def start(
        self, kind: str, data: dict[str, Any], *, wait: bool = True, force: bool = False
    ) -> tuple[AgentRun, bool]:
        """Create (or find) the run, then run it now (`wait`) or queue it for the worker."""
        run, reused = await self.create(kind, data, force=force)
        if run.status in {"queued", "interrupted"}:
            run = await self._launch(run, wait=wait)
        return run, reused

    async def _launch(self, run: AgentRun, *, wait: bool) -> AgentRun:
        if wait:
            await self.repo.commit()
            return await self.execute(run.id)
        await self.repo.enqueue(run)
        run.status = "queued"
        await self.repo.commit()
        return run

    async def resume(self, run_id: str, *, wait: bool = True) -> AgentRun:
        run = await self.get(run_id)
        if run.status in DONE:
            raise ConflictError(f"Run {run_id} already finished ({run.status})")
        run.cancel_requested = False
        return await self._launch(run, wait=wait)

    async def cancel(self, run_id: str) -> AgentRun:
        """Ask a running run to stop after its current step. It can be resumed later."""
        run = await self.get(run_id)
        if run.status in DONE:
            raise ConflictError(f"Run {run_id} already finished ({run.status})")
        run.cancel_requested = True
        if run.status in {"queued", "interrupted"}:
            run.status = "interrupted"
        await self.repo.commit()
        return run

    # -- executing -----------------------------------------------------------

    def _saver(self) -> DurableSaver:
        return DurableSaver(self.checkpoint_store)

    def _deps(self, run: AgentRun, spec) -> Deps:
        async def emit(event: str, payload: dict[str, Any]) -> None:
            await self._emit(run, event, payload)

        store = self._stores[run.kind] if run.kind in self._stores else spec.make_store(self.session)
        return Deps(
            llm=AgentLLM(self.gateway), store=store, emit=emit,
            commit=self.repo.commit, settings=get_settings(),
        )

    async def _emit(self, run: AgentRun, event: str, payload: dict[str, Any] | None = None) -> None:
        if run.id not in self._seq:
            self._seq[run.id] = await self.repo.last_seq(run.id)
        self._seq[run.id] += 1
        body = payload or {}
        await self.repo.add_event(run.id, self._seq[run.id], event, body)
        await self.repo.commit()
        await get_progress_bus().publish(f"run:{run.id}", event, {"run_id": run.id, **body})

    async def execute(self, run_id: str) -> AgentRun:
        """Run (or resume) to the end, or to the first failure. Never raises for graph failures."""
        run = await self.get(run_id)
        if run.status in DONE:
            return run
        spec = get_spec(run.kind)
        deps = self._deps(run, spec)
        graph = spec.build(deps).compile(checkpointer=self._saver())
        cfg = {"configurable": {"thread_id": run.thread_id}}

        snap = await graph.aget_state(cfg)
        finished = bool(snap.values) and not snap.next
        fresh = (not snap.values and not snap.next) or tuple(snap.next) == ("__start__",)
        payload = spec.normalize_input(run.input) if fresh else None

        run.status, run.error, run.error_kind = "running", None, None
        run.attempts += 1
        await self.repo.commit()
        await self._emit(run, "run_started", {"kind": run.kind, "attempt": run.attempts, "resumed": bool(snap.next)})

        done_nodes: set[str] = set()
        stopped = False
        try:
            if not finished:
                async with aclosing(
                    graph.astream(payload, cfg, stream_mode=["updates", "checkpoints"], durability="sync")
                ) as stream:
                    async for mode, chunk in stream:
                        if mode == "checkpoints":
                            # a finished step is saved here; the only safe place to stop
                            run.head_checkpoint_id = chunk["config"]["configurable"]["checkpoint_id"]
                            await self.repo.refresh_cancel(run)
                            if run.cancel_requested:
                                stopped = True
                                break
                            continue
                        for node, update in chunk.items():
                            done_nodes.add(node)
                            await self._emit(
                                run, "step_done",
                                {
                                    "node": node,
                                    "pct": min(99, int(len(done_nodes & set(spec.nodes)) / max(1, len(spec.nodes)) * 100)),
                                    "keys": sorted(update) if isinstance(update, dict) else [],
                                },
                            )
            final = await graph.aget_state(cfg)
        except Exception as exc:  # noqa: BLE001 - classified below
            return await self._failed(run, deps, exc)

        run.cost_usd += deps.llm.cost_usd
        if stopped:
            run.status, run.cancel_requested = "interrupted", False
            await self._emit(run, "run_interrupted", {"reason": "stopped by request"})
        else:
            values = final.values
            run.result = spec.to_result(values)
            run.status = "partial" if values.get("branch_errors") else "succeeded"
            await self._emit(run, "run_finished", {"status": run.status, "warnings": values.get("branch_errors", [])})
        await self.repo.commit()
        get_observability().record("agent.run", measures={"run_id": run.id, "kind": run.kind, "status": run.status})
        return run

    async def _failed(self, run: AgentRun, deps: Deps, exc: Exception) -> AgentRun:
        kind = classify_failure(exc)
        run.cost_usd += deps.llm.cost_usd
        run.error, run.error_kind = str(exc)[:500], kind
        # temporary: stays resumable (the job queue retries it); permanent: finished as failed
        run.status = "interrupted" if kind == TEMPORARY else "failed"
        logger.warning("agent run failed", extra={"run_id": run.id, "kind": run.kind, "error_kind": kind, "error": run.error})
        await self._emit(run, "run_failed" if kind == PERMANENT else "run_retry_later", {"error": run.error, "error_kind": kind})
        await self.repo.commit()
        return run

    # -- examine / replay / branch / compare ---------------------------------

    async def events(self, run_id: str, after_seq: int = 0) -> list[AgentRunEvent]:
        return await self.repo.events(run_id, after_seq)

    async def _graph(self, run: AgentRun):
        spec = get_spec(run.kind)
        return spec, spec.build(self._deps(run, spec)).compile(checkpointer=self._saver())

    async def state(self, run_id: str) -> dict[str, Any]:
        run = await self.get(run_id)
        _, graph = await self._graph(run)
        snap = await graph.aget_state({"configurable": {"thread_id": run.thread_id}})
        return {"values": snap.values, "next": list(snap.next), "checkpoint_id": snap.config["configurable"].get("checkpoint_id")}

    async def history(self, run_id: str) -> list[dict[str, Any]]:
        """Every saved step of this run, oldest first. Pick a `checkpoint_id` to replay or branch."""
        run = await self.get(run_id)
        _, graph = await self._graph(run)
        out = []
        async for s in graph.aget_state_history({"configurable": {"thread_id": run.thread_id}}):
            out.append(
                {
                    "checkpoint_id": s.config["configurable"]["checkpoint_id"],
                    "step": s.metadata.get("step"),
                    "next": list(s.next),
                    "state_keys": sorted(s.values),
                    "created_at": s.created_at,
                }
            )
        out.reverse()
        return out

    async def _fork(self, run_id: str, checkpoint_id: str, origin: str, patch: dict[str, Any] | None) -> AgentRun:
        parent = await self.get(run_id)
        spec, graph = await self._graph(parent)
        saver: DurableSaver = graph.checkpointer  # type: ignore[assignment]
        child_id = uuid.uuid4().hex
        try:
            await saver.fork(parent.thread_id, child_id, checkpoint_id)
        except KeyError:
            raise NotFoundError(f"Checkpoint not found in run {run_id}: {checkpoint_id}") from None
        if patch:
            bad = sorted(set(patch) - set(spec.patchable))
            if bad:
                raise ValidationAppError(
                    f"Cannot change {bad} when branching a {parent.kind} run; allowed: {list(spec.patchable)}"
                )
            snap = await graph.aget_state({"configurable": {"thread_id": child_id}})
            await graph.aupdate_state(snap.config, patch, as_node=await self._as_node(graph, snap))
        child = self._new_run(
            parent.kind, parent.input, id=child_id, thread_id=child_id, origin=origin,
            parent_run_id=parent.id, fork_checkpoint_id=checkpoint_id,
        )
        await self.repo.add(child)
        return child

    @staticmethod
    async def _as_node(graph, snap) -> str:
        """The node whose output produced this checkpoint (so a patch is applied 'as' that node)."""
        parent_cfg = snap.parent_config
        if parent_cfg is None:
            return "__start__"
        parent = await graph.aget_state(parent_cfg)
        return parent.next[0] if parent.next else "__start__"

    async def replay(self, run_id: str, checkpoint_id: str, *, wait: bool = True) -> AgentRun:
        child = await self._fork(run_id, checkpoint_id, "replay", None)
        return await self._launch(child, wait=wait)

    async def branch(
        self, run_id: str, checkpoint_id: str, patch: dict[str, Any], *, wait: bool = True
    ) -> AgentRun:
        child = await self._fork(run_id, checkpoint_id, "branch", patch)
        return await self._launch(child, wait=wait)

    async def compare(self, run_a: str, run_b: str) -> dict[str, Any]:
        a, b = await self.get(run_a), await self.get(run_b)
        return {
            "a": {"run_id": a.id, "origin": a.origin, "status": a.status, "cost_usd": a.cost_usd},
            "b": {"run_id": b.id, "origin": b.origin, "status": b.status, "cost_usd": b.cost_usd},
            "result": diff_results(a.result or {}, b.result or {}),
        }
