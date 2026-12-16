"""M6 end-to-end tests: real Postgres + pgvector, offline HashEmbedder, fake LLM.

Skipped automatically when Postgres is not reachable.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.assistants.knowledge import NO_ANSWER_TEXT, DocumentQAAssistant, TabularAssistant
from app.db.models import Chunk, Document, IndexState, Job
from app.db.session import reset_engine
from app.knowledge.boundary import KnowledgeBoundaryError
from app.knowledge.embeddings import HashEmbedder, set_embedder
from app.knowledge.indexer import KnowledgeIndexer
from app.knowledge.quality import QualityService
from app.knowledge.retrieval import Retriever
from app.llm.gateway import LLMGateway
from app.llm.ledger import InMemoryLedger
from app.llm.providers import FakeProvider
from app.llm.registry import ModelRegistry
from app.llm.types import ProviderResponse
from app.services.jobs import JobService
from app.services.knowledge import KnowledgeService
from app.settings import get_settings, get_settings_manager
from app.worker import process_one
from tests._db import create_schema

import asyncio


@pytest.fixture
async def env(tmp_path: Path):
    """Seed a tiny knowledge folder + clean tables. Yields (factory, root)."""
    engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
    try:
        async with engine.begin() as conn:
            await create_schema(conn)
            await conn.execute(
                text("TRUNCATE chunk_embeddings, chunks, documents, index_state, quality_runs, job_attempts, jobs CASCADE")
            )
    except OSError:
        await engine.dispose()
        pytest.skip("Postgres not available")

    root = tmp_path / "knowledge"
    (root / "hr").mkdir(parents=True)
    (root / "work").mkdir()
    (root / "accountant").mkdir()
    (root / "hr" / "leave-policy-2025.md").write_text(
        "# Leave policy\n\nEmployees receive 20 days of annual leave.\n", encoding="utf-8"
    )
    (root / "hr" / "leave-policy-2026.md").write_text(
        "# Leave policy\n\nEmployees receive 25 days of annual leave.\n", encoding="utf-8"
    )
    (root / "work" / "roadmap.md").write_text(
        "# Roadmap\n\nThe Beacon pilot launches in March with three retail partners.\n", encoding="utf-8"
    )
    (root / "work" / "roadmap-copy.md").write_text(
        "# Roadmap\n\nThe Beacon pilot launches in March with three retail partners.\n", encoding="utf-8"
    )
    (root / "work" / "salaries.md").write_text(
        "# Compensation bands\n\nSenior engineer salary band is confidential.\n", encoding="utf-8"
    )
    (root / "work" / "budget.csv").write_text(
        "project,cost\nAlpha,100\nBeacon,250\nAlpha,50\n", encoding="utf-8"
    )
    (root / "work" / "broken.docx").write_bytes(b"\x00garbage" * 20)
    (root / "work" / "blob.bin").write_bytes(b"\x00\x01\x02")
    (root / "accountant" / "tax-return.md").write_text(
        "# Tax\n\nThe secret ledger total is 99999 dollars.\n", encoding="utf-8"
    )
    (root / "documents-catalog.json").write_text(
        json.dumps(
            {
                "documents": [
                    {"path": "work/salaries.md", "group": "Work", "project": "General",
                     "category": "HR", "sensitivity": "Restricted"},
                ]
            }
        ),
        encoding="utf-8",
    )

    manager = get_settings_manager()
    manager._settings = manager.settings.model_copy(
        update={"workspace_roots": str(root), "embedding_backend": "hash", "rag_min_similarity": 0.5}
    )
    set_embedder(HashEmbedder())
    reset_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory, root
    set_embedder(None)
    await engine.dispose()
    reset_engine()


def _gateway(*replies: str):
    provider = FakeProvider([ProviderResponse(r, 10, 10) for r in replies])
    return LLMGateway(provider=provider, registry=ModelRegistry(), ledger=InMemoryLedger()), provider


async def _paths(factory, status: str | None = None) -> set[str]:
    async with factory() as s:
        stmt = select(Document.rel_path)
        if status:
            stmt = stmt.where(Document.status == status)
        return set(await s.scalars(stmt))


# -- indexing --------------------------------------------------------------


async def test_index_respects_boundary_formats_and_failures(env) -> None:
    factory, root = env
    report = await KnowledgeIndexer(factory).index(root)

    indexed = await _paths(factory, "indexed")
    assert "accountant/tax-return.md" not in await _paths(factory)  # denied neighbour never indexed
    assert {"hr/leave-policy-2025.md", "hr/leave-policy-2026.md", "work/roadmap.md", "work/budget.csv"} <= indexed
    assert "work/broken.docx" in await _paths(factory, "failed")  # damaged file degrades, run continues
    assert report.failed == 1 and report.unsupported == 1 and report.errors
    assert "work/blob.bin" in await _paths(factory, "unsupported")  # visible, with a reason
    async with factory() as s:
        row = await s.scalar(select(Document).where(Document.rel_path == "work/blob.bin"))
        assert "Unsupported" in row.error
    async with factory() as s:
        state = await s.scalar(select(IndexState))
        assert state.status == "idle" and state.files_total == report.total


async def test_incremental_skip_modify_and_prune(env) -> None:
    factory, root = env
    idx = KnowledgeIndexer(factory)
    await idx.index(root)

    again = await idx.index(root)
    assert again.indexed == 0 and again.unchanged >= 5  # nothing re-embedded

    road = root / "work" / "roadmap.md"
    road.write_text("# Roadmap\n\nThe Beacon pilot now launches in April.\n", encoding="utf-8")
    changed = await idx.index(root)
    assert changed.indexed == 1

    (root / "work" / "roadmap-copy.md").unlink()
    pruned = await idx.index(root)
    assert pruned.pruned == 1
    assert "work/roadmap-copy.md" not in await _paths(factory)


async def test_cancel_then_resume_has_no_duplicates(env) -> None:
    factory, root = env
    idx = KnowledgeIndexer(factory)
    seen = {"n": 0}

    async def cancel_after_two() -> bool:
        seen["n"] += 1
        return seen["n"] > 3  # simulates a crash/cancel part-way through

    partial = await idx.index(root, should_cancel=cancel_after_two)
    assert partial.cancelled
    async with factory() as s:
        assert (await s.scalar(select(func.count(Document.id)))) < 6  # genuinely partial

    resumed = await idx.index(root)
    assert not resumed.cancelled
    async with factory() as s:
        dupes = await s.scalar(
            text("SELECT count(*) FROM (SELECT document_id, ordinal FROM chunks GROUP BY 1,2 HAVING count(*) > 1) x")
        )
        orphans = await s.scalar(
            text("SELECT count(*) FROM chunks c LEFT JOIN chunk_embeddings e ON e.chunk_id = c.id WHERE e.chunk_id IS NULL")
        )
    assert dupes == 0 and orphans == 0


async def test_repair_and_rebuild(env) -> None:
    factory, root = env
    idx = KnowledgeIndexer(factory)
    await idx.index(root)
    async with factory() as s:  # damage the index: wipe chunks of one doc, keep its row
        await s.execute(text("DELETE FROM chunks WHERE document_id = (SELECT id FROM documents WHERE rel_path='work/roadmap.md')"))
        await s.commit()
    await idx.repair(root)
    async with factory() as s:
        n = await s.scalar(
            select(func.count(Chunk.id)).join(Document, Document.id == Chunk.document_id).where(Document.rel_path == "work/roadmap.md")
        )
    assert n >= 1

    rebuilt = await idx.rebuild(root)
    assert rebuilt.indexed >= 5


async def test_enqueue_outside_roots_is_denied(env, tmp_path: Path) -> None:
    factory, root = env
    async with factory() as s:
        with pytest.raises(KnowledgeBoundaryError):
            await KnowledgeService(s).enqueue_index(str(tmp_path))
        job_id, _ = await KnowledgeService(s).enqueue_index(str(root / "hr"))
        await s.commit()
        assert (await s.get(Job, job_id)).kind == "index_folder"


async def test_index_runs_as_worker_job(env) -> None:
    factory, root = env
    async with factory() as s:
        job_id, _ = await KnowledgeService(s).enqueue_index(str(root))
        await s.commit()
    assert await process_one("test-worker", asyncio.Semaphore(1))
    async with factory() as s:
        job = await s.get(Job, job_id)
        assert job.status == "succeeded" and job.result["indexed"] >= 5


async def test_stale_running_job_is_reclaimed(env) -> None:
    from datetime import datetime, timedelta, timezone

    factory, root = env
    async with factory() as s:
        svc = JobService(s)
        job = await svc.enqueue(kind="echo", payload={})
        await s.commit()
        claimed = await svc.claim_next("dead-worker")
        claimed.locked_at = datetime.now(timezone.utc) - timedelta(seconds=get_settings().job_lock_timeout_s + 60)
        await s.commit()
        assert await svc.reclaim_stale() == 1
        await s.commit()
        assert (await s.get(Job, job.id)).status == "queued"


# -- retrieval -------------------------------------------------------------


async def test_search_cites_boundary_sensitivity_and_conflicts(env) -> None:
    factory, root = env
    await KnowledgeIndexer(factory).index(root)
    async with factory() as s:
        res = await Retriever(s).search("How many days of annual leave do employees get?")
        assert not res.no_answer
        files = {p.rel_path for p in res.passages}
        assert {"hr/leave-policy-2025.md", "hr/leave-policy-2026.md"} <= files
        assert res.conflicts and res.conflicts[0].unit == "day"
        assert all(p.source_id.startswith("S") for p in res.passages)
        assert all("accountant" not in p.rel_path for p in res.passages)

        # copies collapse into one passage
        road = await Retriever(s).search("When does the Beacon pilot launch?")
        roadmap = [p for p in road.passages if p.rel_path.startswith("work/roadmap")]
        assert len(roadmap) == 1 and roadmap[0].also_in

        # Restricted material is filtered by default (max Confidential) ...
        secret = await Retriever(s).search("Senior engineer salary band")
        assert all(p.rel_path != "work/salaries.md" for p in secret.passages)
        # ... and available when the cap is raised explicitly
        allowed = await Retriever(s).search("Senior engineer salary band", max_sensitivity="Restricted")
        assert any(p.rel_path == "work/salaries.md" for p in allowed.passages)

        # denied folder content never answers, even when asked for directly
        denied = await Retriever(s).search("secret ledger total dollars")
        assert denied.no_answer


async def test_unknown_question_gives_no_answer(env) -> None:
    factory, root = env
    await KnowledgeIndexer(factory).index(root)
    async with factory() as s:
        res = await Retriever(s).search("What is the chief executive's pet parrot called?")
        assert res.no_answer


async def test_removed_root_stops_serving(env) -> None:
    factory, root = env
    await KnowledgeIndexer(factory).index(root)
    manager = get_settings_manager()
    manager._settings = manager.settings.model_copy(update={"workspace_roots": str(root / "hr")})
    async with factory() as s:
        res = await Retriever(s).search("When does the Beacon pilot launch?")
        assert res.no_answer  # work/ is no longer under an allowed root


# -- quality ---------------------------------------------------------------


async def test_quality_score_is_stored_with_regression_flag(env) -> None:
    factory, root = env
    await KnowledgeIndexer(factory).index(root)
    questions = [
        {"id": "a", "kind": "answerable", "question": "When does the Beacon pilot launch?",
         "expect_any": ["March"], "expect_doc": ["roadmap"]},
        {"id": "u", "kind": "unknown", "question": "What is the chief executive's pet parrot called?"},
        {"id": "c", "kind": "contradiction", "question": "How many days of annual leave?", "expect_unit": "day"},
    ]
    async with factory() as s:
        first = await QualityService(s).run(questions)
        await s.commit()
        assert first.total == 3 and first.passed == 3 and first.score == 1.0

        bad = await QualityService(s).run(questions + [{"id": "x", "kind": "answerable", "question": "When does the Beacon pilot launch?", "expect_any": ["nonexistent fact"]}])
        await s.commit()
        assert bad.score < first.score and bad.details["regression"] is True
        assert len(await QualityService(s).history()) == 2


# -- assistants ------------------------------------------------------------


async def test_document_assistant_cites_and_surfaces_conflict(env) -> None:
    factory, root = env
    await KnowledgeIndexer(factory).index(root)
    gw, provider = _gateway("Leave differs by version: 20 days [S1] vs 25 days [S2].")
    async with factory() as s:
        reply = await DocumentQAAssistant(s, gw).chat("How many days of annual leave do employees get?")
        await s.commit()
    assert "[S1]" in reply.text and "Sources:" in reply.text
    assert "Conflicting information" in reply.text  # appended by code, not left to the model
    assert reply.sources and reply.conflicts
    system_prompt = provider.calls[0][1][0].content
    assert "hr/leave-policy-2026.md" in system_prompt and "accountant" not in system_prompt


async def test_document_assistant_no_answer_makes_no_llm_call(env) -> None:
    factory, root = env
    await KnowledgeIndexer(factory).index(root)
    gw, provider = _gateway("SHOULD NOT BE USED")
    async with factory() as s:
        reply = await DocumentQAAssistant(s, gw).chat("What is the chief executive's pet parrot called?")
        await s.commit()
    assert reply.text == NO_ANSWER_TEXT and provider.calls == []


async def test_tabular_assistant_computes_in_code(env) -> None:
    factory, root = env
    await KnowledgeIndexer(factory).index(root)
    action = 'ACTION {"tool": "aggregate", "args": {"table": "budget.csv", "column": "cost", "op": "sum", "group_by": "project"}}'
    gw, provider = _gateway(action, "Alpha costs 150 and Beacon costs 250 (work/budget.csv).")
    async with factory() as s:
        reply = await TabularAssistant(s, gw).chat("What does each project cost?")
        await s.commit()
    assert reply.tool_calls and '"Alpha": 150' in reply.tool_calls[0]["result"]
    assert "150" in reply.text
    assert "TOOL_RESULT" in provider.calls[1][1][-1].content


# -- unified chat ----------------------------------------------------------


async def test_unified_chat_routes_question_to_documents_and_task_to_notes(env) -> None:
    from app.assistants.router import AssistantRouter

    factory, root = env
    await KnowledgeIndexer(factory).index(root)
    gw, provider = _gateway(
        '{"assistant": "documents", "reason": "asks about a policy"}',
        "Leave differs by version: 20 days [S1] vs 25 days [S2].",
        '{"assistant": "notes", "reason": "save a note"}',
        'ACTION {"tool": "create_note", "args": {"title": "Vendor", "body": "prefers email"}}',
    )
    async with factory() as s:
        router = AssistantRouter(s, gw)
        reply, decision = await router.chat("How many days of annual leave do employees get?")
        assert decision.assistant == "documents" and decision.method == "llm"
        assert "Sources:" in reply.text and reply.cost_usd > 0

        reply2, decision2 = await router.chat("Note that the vendor prefers email")
        assert decision2.assistant == "notes"
        assert reply2.tool_calls and reply2.tool_calls[0]["tool"] == "create_note"
        await s.commit()
