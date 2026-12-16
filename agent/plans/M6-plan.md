# M6 plan — Knowledge and RAG

## Risks

- Model download: `fastembed` fetches `sentence-transformers/all-MiniLM-L6-v2` once on first use (needs internet once; offline afterwards).
- pgvector must exist in the DB (`init-vector.sql` only runs on a *fresh* volume; Alembic `env.py` and `tests/_db.py` also run `CREATE EXTENSION IF NOT EXISTS vector`).
- Changing the embedding dimension (384) needs a migration and a full re-index.
- Heuristic contradiction detection only sees numeric/date facts; paraphrased conflicts are missed.
- Seed `documents/` was not available while building; the question set ships with unknown/contradiction questions and `todo` answerable ones to fill from real facts.

## Assumptions

- Embeddings + vectors in pgvector; keyword via Postgres FTS (see G9, G11–G13 in `docs/ASSUMPTIONS-AND-GAPS.md`).
- The boundary is M3's `WORKSPACE_ROOTS` (`;`-separated); `documents-catalog.json` sits in or one level above the indexed root; its paths are relative to `documents/`.
- Local embeddings are free; they are still recorded as `knowledge.index` observability entries with `cost=0.0`.

## Gaps in the brief

- "Embed via gateway" — Anthropic has no embeddings API, so a dedicated local embed path is used.
- Which version of a document is "right" is not decided by the system; both are shown (G12).
- Quality score grades retrieval, not wording, so it is deterministic and free to run in CI.

## Done when

- [x] Folder index via jobs; multi-format (md/txt/html/json/csv/tsv/xlsx/pdf/docx/pptx; damaged files recorded as `failed`)
- [x] Hybrid retrieve + rerank + explanation (G9)
- [x] Access boundary respected (allowlist + denied dirs + sensitivity cap, re-checked at read time)
- [x] Incremental index (size/mtime then sha256); crash recovery (per-file transaction, resume, stale-job reclaim, repair, rebuild)
- [x] Quality score on your question set (`quality_runs`, regression flag)
- [x] Contradiction surfacing; cited answers (`[S#]` + Sources footer + conflict block added by code)
- [x] Doc / research / tabular assistants; empty-corpus behaviour (fixed reply, no LLM call)
- [ ] Self-verified on a machine with Docker (DB tests in `tests/test_knowledge_db_m6.py`)
- [ ] Questions filled from real seed facts; tag `m6-rag`
