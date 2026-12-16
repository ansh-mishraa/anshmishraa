"""Durable LangGraph checkpoints in Postgres.

LangGraph's InMemorySaver already implements every checkpoint operation (history, time travel,
pending writes of half-finished parallel steps). `DurableSaver` keeps it as a per-run cache and
writes the thread's whole checkpoint state to Postgres after every checkpoint/write, and loads it
back when a thread is first touched. So a restarted service resumes from the last finished step.

Why not the official AsyncPostgresSaver: it needs psycopg 3 async, which does not run on the default
Windows event loop, and it opens a second kind of DB connection. This one reuses the app's asyncpg
engine. (State is pickled; it is only ever written and read by this app, on this machine.)
"""

from __future__ import annotations

import pickle
from collections import defaultdict
from typing import Any, Protocol

from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.dialects.postgresql import insert

from app.db.models import AgentCheckpoint
from app.db.session import session_scope

_TABLES = ("writes", "blobs", "transcripts", "transcript_entries")


class CheckpointStore(Protocol):
    async def load(self, thread_id: str) -> bytes | None: ...
    async def save(self, thread_id: str, data: bytes) -> None: ...
    async def delete(self, thread_id: str) -> None: ...


class MemoryCheckpointStore:
    """Dict-backed store (tests, or a simulated 'restart': reuse it with a new DurableSaver)."""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    async def load(self, thread_id: str) -> bytes | None:
        return self.data.get(thread_id)

    async def save(self, thread_id: str, data: bytes) -> None:
        self.data[thread_id] = data

    async def delete(self, thread_id: str) -> None:
        self.data.pop(thread_id, None)


class DbCheckpointStore:
    """Postgres table `agent_checkpoints`; each write is its own short transaction (durable at once)."""

    async def load(self, thread_id: str) -> bytes | None:
        async with session_scope() as session:
            row = await session.get(AgentCheckpoint, thread_id)
            return bytes(row.data) if row is not None else None

    async def save(self, thread_id: str, data: bytes) -> None:
        stmt = insert(AgentCheckpoint).values(thread_id=thread_id, data=data)
        stmt = stmt.on_conflict_do_update(index_elements=["thread_id"], set_={"data": data})
        async with session_scope() as session:
            await session.execute(stmt)

    async def delete(self, thread_id: str) -> None:
        async with session_scope() as session:
            row = await session.get(AgentCheckpoint, thread_id)
            if row is not None:
                await session.delete(row)


class DurableSaver(InMemorySaver):
    def __init__(self, store: CheckpointStore) -> None:
        super().__init__()
        self.store = store
        self._loaded: set[str] = set()

    # -- persistence -----------------------------------------------------

    def _snapshot(self, thread_id: str) -> bytes:
        state: dict[str, Any] = {
            "storage": {ns: dict(cps) for ns, cps in self.storage.get(thread_id, {}).items()}
        }
        for name in _TABLES:
            table = getattr(self, name)
            state[name] = {k: v for k, v in table.items() if k[0] == thread_id}
        return pickle.dumps(state, protocol=4)

    def _restore(self, thread_id: str, data: bytes) -> None:
        state = pickle.loads(data)  # noqa: S301 - written by this app only
        self.storage[thread_id] = defaultdict(dict, {ns: dict(c) for ns, c in state["storage"].items()})
        for name in _TABLES:
            getattr(self, name).update(state.get(name, {}))

    async def _ensure(self, thread_id: str | None) -> None:
        if not thread_id or thread_id in self._loaded:
            return
        data = await self.store.load(thread_id)
        if data:
            self._restore(thread_id, data)
        self._loaded.add(thread_id)

    async def _persist(self, thread_id: str) -> None:
        await self.store.save(thread_id, self._snapshot(thread_id))

    @staticmethod
    def _thread(config: Any) -> str | None:
        return (config or {}).get("configurable", {}).get("thread_id")

    # -- overridden async API -------------------------------------------

    async def aget_tuple(self, config):  # type: ignore[override]
        await self._ensure(self._thread(config))
        return await super().aget_tuple(config)

    async def alist(self, config, *, filter=None, before=None, limit=None):  # type: ignore[override]
        await self._ensure(self._thread(config))
        async for item in super().alist(config, filter=filter, before=before, limit=limit):
            yield item

    async def aput(self, config, checkpoint, metadata, new_versions):  # type: ignore[override]
        thread_id = self._thread(config)
        await self._ensure(thread_id)
        result = await super().aput(config, checkpoint, metadata, new_versions)
        await self._persist(thread_id)  # type: ignore[arg-type]
        return result

    async def aput_writes(self, config, writes, task_id, task_path=""):  # type: ignore[override]
        thread_id = self._thread(config)
        await self._ensure(thread_id)
        await super().aput_writes(config, writes, task_id, task_path)
        await self._persist(thread_id)  # type: ignore[arg-type]

    async def adelete_thread(self, thread_id: str) -> None:  # type: ignore[override]
        await super().adelete_thread(thread_id)
        await self.store.delete(thread_id)
        self._loaded.discard(thread_id)

    # -- time travel: copy a thread up to one checkpoint into a new thread --------------

    async def fork(self, src_thread: str, dst_thread: str, checkpoint_id: str) -> None:
        """New thread whose latest checkpoint is `checkpoint_id` of `src_thread`.

        Only that checkpoint and its ancestors are copied (not the writes made *from* it), so
        resuming the new thread re-executes everything after it, independently of the source.
        """
        await self._ensure(src_thread)
        cps = self.storage.get(src_thread, {}).get("", {})
        if checkpoint_id not in cps:
            raise KeyError(checkpoint_id)
        keep: list[str] = []
        cursor: str | None = checkpoint_id
        while cursor is not None and cursor in cps:
            keep.append(cursor)
            cursor = cps[cursor][2]
        self.storage[dst_thread] = defaultdict(dict, {"": {c: cps[c] for c in keep}})
        for (thread, ns, cp), writes in list(self.writes.items()):
            if thread == src_thread and cp in keep and cp != checkpoint_id:
                self.writes[(dst_thread, ns, cp)] = dict(writes)
        for key, value in list(self.blobs.items()):
            if key[0] == src_thread:
                self.blobs[(dst_thread, *key[1:])] = value
        for name in ("transcripts", "transcript_entries"):
            table = getattr(self, name)
            for key, value in list(table.items()):
                if key[0] == src_thread:
                    table[(dst_thread, *key[1:])] = value
        self._loaded.add(dst_thread)
        await self._persist(dst_thread)
