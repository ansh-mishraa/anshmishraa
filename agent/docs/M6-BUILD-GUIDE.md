# M6 — Knowledge and RAG

**Builds on:** M2 search/history; M3 boundary; M4 import jobs; M5 gateway/usage/context  
**Before you code:** fill [plans/M6-plan.md](../plans/M6-plan.md)

Vectors live in **pgvector** on the same Postgres. Keyword side: Postgres FTS.

## Done when

Folder indexing via jobs; hybrid retrieve + rerank; boundary; incremental/crash-safe index; quality score; contradictions; cited answers; doc/research/tabular assistants; sensible empty hits.

## Steps

### 1. Schema

- [ ] Tables: documents, chunks, embeddings (`vector` column), index_state, quality_runs
- [ ] Migration enables/uses `vector` extension (already in `init-vector.sql`)

### 2. Ingest pipeline

- [ ] Loaders for md/txt/html/csv/pdf/docx/xlsx (degrade gracefully on `documents/misc/`)
- [ ] Split → embed (via gateway or dedicated embed path; costs recorded) → upsert chunks
- [ ] Import runs as M4 job: resume + cancel

### 3. Incremental + recovery

- [ ] Hash/mtime skip unchanged files
- [ ] Partial crash: resume without duplicate poison
- [ ] Rebuild/repair damaged index command

### 4. Hybrid retrieval + rerank

- [ ] Keyword (FTS) + vector search
- [ ] Rerank merge; write how in gap G9
- [ ] Return passages with scores/sources

### 5. Boundary

- [ ] Index and retrieve only under allowlisted roots
- [ ] Answers must not use `accountant` / `journal` / `workspace-old` when denied
- [ ] Use `documents-catalog.json` sensitivity labels in tests

### 6. Quality score

- [ ] Build your own question set from real seed facts (include unknowns + contradictions)
- [ ] Metric stored over time so regressions are visible

### 7. Contradictions

- [ ] Detect conflicting passages (e.g. charter v1 vs v2, leave 2025 vs 2026)
- [ ] Surface to user; do not silently pick one without saying so

### 8. Assistants

- [ ] Q&A over docs with citations
- [ ] Multi-doc research
- [ ] Tabular (CSV/XLSX) questions
- [ ] Explicit behaviour when corpus has no answer

### 9. Tests + close

- [ ] Fake embeddings/LLM in unit tests
- [ ] Tag `m6-rag`

## Seed probes

- `documents/**`, `documents-catalog.json`
- Copies (`-copy`), v1/v2, `misc/` broken files
- Neighbour folders that must stay out

## Acceptance

| Deliverable | Evidence |
|-------------|----------|
| Index via jobs | job tests |
| Hybrid + rerank | written method + tests |
| Boundary | denial tests |
| Incremental + recover | crash/resume test |
| Quality score | stored metric |
| Contradictions | surfaced in answer |
| Cited answers | source ids |
| Three assistants + empty | demos/tests |
