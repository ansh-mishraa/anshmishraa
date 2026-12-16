# M6 implementation guide — Knowledge and RAG

Hands-on companion to [M6-BUILD-GUIDE.md](M6-BUILD-GUIDE.md) (the checklist). Everything below is already built;
this tells you what each file does, what to install/run on a machine with Docker, and how to prove it works.

**Branch:** `milestone/m6-rag`   **Tag when done:** `m6-rag`

## 0. What you end up with

```text
POST /v1/knowledge/index ──▶ jobs (index_folder) ──▶ worker ──▶ knowledge/indexer.py
                                                         │  per file, ONE transaction:
                                                         │  load → chunk → embed → documents/chunks/chunk_embeddings
                                                         ▼
 POST /v1/knowledge/search ─▶ knowledge/retrieval.py: FTS + pgvector → RRF → threshold → copies collapsed
                                  ▲                    → sibling versions → contradictions
                                  │
 POST /v1/chat ──▶ assistants/router.py ──▶ documents | research | tabular (assistants/knowledge.py)
                                        └─▶ calendar | tasks | notes | personalised | chatbot (earlier milestones)
```

(`POST /v1/assistants/{kind}/chat` still exists for talking to one assistant directly.)

## 1. Install

```powershell
cd "C:\Users\Ansh Mishra\Desktop\test\agent"
uv sync        # pgvector, fastembed, pypdf, python-docx, openpyxl, python-pptx, beautifulsoup4 already in pyproject
docker compose up -d --build        # Postgres + pgvector; wait until healthy
```

Your `.env` must already have the earlier settings (`APP_DB_*`, `API_TOKEN`, `ANTHROPIC_API_KEY`). Add (see `.env.example`):

```text
WORKSPACE_ROOTS=C:\path\to\seed-data\documents;C:\path\to\seed-data\files\workspace
EMBEDDING_BACKEND=fastembed        # local ONNX model; "hash" = fully offline lexical stand-in for dev/tests
EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2     # 384-d; for Hindi+English use sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
RAG_MAX_SENSITIVITY=Confidential
```

`WORKSPACE_ROOTS` is the **same M3 access boundary** used by the file API: only folders inside it can be indexed or served.
Sibling folders such as `files/accountant` and `files/journal` are simply not listed, and the folder names in `KNOWLEDGE_DENIED_DIRS`
(`accountant`, `journal`, `workspace-old`) are skipped even if a root happens to contain them.
Keep `documents-catalog.json` either inside the indexed folder or directly above it (as in the seed tree, where it sits next to `documents/`);
its paths are relative to `documents/` and give each file its group/project/category/sensitivity.

**Embeddings** run locally with `fastembed` (ONNX, no torch): `all-MiniLM-L6-v2` (Microsoft/sentence-transformers, ~90 MB). The model is
downloaded once on first use and cached; after that everything is offline. To pre-download on a connected machine run
`uv run python -c "from fastembed import TextEmbedding; TextEmbedding('sentence-transformers/all-MiniLM-L6-v2')"`. Both suggested models
output 384 dimensions, so the table does not change. Switching to another model name re-embeds everything automatically on the next index run.

## 2. Migration

```powershell
uv run alembic revision --autogenerate -m "m4_m5_m6"
# open the new file in alembic/versions: confirm it creates jobs, llm_usage, documents, chunks,
# chunk_embeddings (Vector(384)), index_state, quality_runs, and imports pgvector.sqlalchemy
uv run alembic upgrade head
```

If `alembic/versions/` was empty before (only `.gitkeep`), this one revision creates **every** table from M2 onwards, not just M4–M6; that is fine
(name it `initial_schema` if you prefer). If your database already has tables from `create_all`, use a fresh database/volume first
(`docker compose down -v` deletes the data) so autogenerate sees a clean slate.

`alembic/env.py` runs `CREATE EXTENSION IF NOT EXISTS vector` before migrating and imports all models.

## 3. Files (build order) and what each does

| # | File | Purpose |
|---|------|---------|
| 1 | `db/models/knowledge.py` | `documents`, `chunks` (tsvector + GIN), `chunk_embeddings` (vector 384), `index_state`, `quality_runs` |
| 2 | `knowledge/embeddings.py` | `FastEmbedEmbedder` (real), `HashEmbedder` (offline/test), pgvector text literal |
| 3 | `knowledge/loaders.py` | md/txt/html/json/csv/tsv/xlsx/pdf/docx/pptx; damaged → `LoaderError`, unknown → `UnsupportedFormat` |
| 4 | `knowledge/chunking.py` | paragraph-aware chunks with heading as `section`, overlap on long blocks |
| 5 | `knowledge/catalog.py` | `documents-catalog.json` labels, sensitivity order, `family_key` (v1/v2, 2025/2026, `-copy`) |
| 6 | `knowledge/boundary.py` | M3 `WORKSPACE_ROOTS` boundary + denied folder names + read-time re-check (`within=` to narrow per assistant) |
| 7 | `knowledge/indexer.py` | incremental, crash-safe, resumable, cancellable; `index` / `repair` / `rebuild`; prunes deleted files |
| 8 | `knowledge/retrieval.py` | hybrid search + RRF + explanation + empty-hit gate (gap G9) |
| 9 | `knowledge/contradictions.py` | conflicting facts between versions (gap G12) |
| 10 | `knowledge/quality.py` + `questions.seed.json` | retrieval quality score stored in `quality_runs` |
| 11 | `knowledge/tabular.py` | exact sum/avg/min/max/count/top-rows over CSV/XLSX |
| 12 | `jobs/handlers.py` | `index_folder` job (commits progress, honours cancel) |
| 13 | `services/jobs.py` | `reclaim_stale()` requeues jobs whose worker died; progress updates heartbeat `locked_at` |
| 14 | `assistants/knowledge.py` | `documents` (cited Q&A), `research` (multi-doc), `tabular` (tools) |
| 15 | `api/v1/knowledge.py`, `schemas/knowledge.py`, `services/knowledge.py` | `/v1/knowledge/*` endpoints |
| 16 | `assistants/router.py`, `assistants/kinds.py` (`NotesAssistant`), `api/v1/llm.py` | `POST /v1/chat` single front door (section 7b) |
| 17 | `knowledge/__main__.py` | CLI: `python -m app.knowledge index|repair|rebuild|quality` |
| 18 | `tests/_db.py`, `tests/test_knowledge_*_m6.py`, `tests/test_router_pure.py` | tests (section 6) |

## 4. Run it

Terminal 1 (API) and terminal 2 (worker):

```powershell
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
uv run python -m app.worker
```

The first index run downloads the embedding model (needs internet once). The commands below read the token from your shell, not from `.env`, so set it first
(use the same value as `API_TOKEN` in `.env`):

```powershell
$env:API_TOKEN = "<your API_TOKEN from .env>"
$h = @{ Authorization = "Bearer $env:API_TOKEN" }
# index (queued as a job)
Invoke-RestMethod -Method Post -Headers $h -ContentType application/json http://127.0.0.1:8000/v1/knowledge/index `
  -Body '{"path":"C:\\path\\to\\seed-data\\documents"}'
Invoke-RestMethod -Headers $h http://127.0.0.1:8000/v1/knowledge/status       # live progress
Invoke-RestMethod -Headers $h "http://127.0.0.1:8000/v1/knowledge/documents?status=failed"        # damaged files (misc/broken-report.pdf)
Invoke-RestMethod -Headers $h "http://127.0.0.1:8000/v1/knowledge/documents?status=unsupported"   # .xyz, .png ... with the reason
Invoke-RestMethod -Headers $h "http://127.0.0.1:8000/v1/knowledge/documents?status=empty"         # empty.txt, scanned PDFs

# search (shows ranks, similarity, coverage, conflicts)
Invoke-RestMethod -Method Post -Headers $h -ContentType application/json http://127.0.0.1:8000/v1/knowledge/search `
  -Body '{"query":"How many days of annual leave do employees get?"}'

# cited answer (use the single front door; the router picks the documents assistant)
Invoke-RestMethod -Method Post -Headers $h -ContentType application/json http://127.0.0.1:8000/v1/chat `
  -Body '{"message":"How many days of annual leave do employees get?"}'
```

Without the worker/API: `uv run python -m app.knowledge index|repair|rebuild PATH` and `uv run python -m app.knowledge quality`.

Modes for `POST /v1/knowledge/index`: `"mode":"index"` (default, skips unchanged), `"repair"` (retry failed docs, fix docs whose chunks are missing, prune), `"rebuild"` (drop everything under the root and re-index), plus `"force":true` to re-embed everything.

## 5. Make the quality score meaningful

Edit `src/app/knowledge/questions.seed.json`. Replace the two `todo` entries with real facts from the seed documents
(`expect_any` = text that must appear in a retrieved passage, `expect_doc` = path fragment), add more answerable ones
(incl. spreadsheet facts, facts present in only one place), more `unknown` ones, and `contradiction` ones
(charter v1/v2, leave policy 2025/2026). Then:

```powershell
Invoke-RestMethod -Method Post -Headers $h http://127.0.0.1:8000/v1/knowledge/quality/run
Invoke-RestMethod -Headers $h http://127.0.0.1:8000/v1/knowledge/quality     # history; details.regression = true if score dropped
```

Run it after every change to chunking, thresholds or embedder.

## 6. Tests

```powershell
uv run pytest tests/test_knowledge_pure_m6.py tests/test_router_pure.py -q   # no DB: chunking, loaders, boundary, RRF, contradictions, tabular, router
uv run pytest tests/test_knowledge_db_m6.py -q       # needs Docker/Postgres: index, incremental, resume, repair, jobs, search, assistants
uv run pytest -q                                      # whole suite; earlier milestones must still pass
```

Covered by the DB tests: denied folder never indexed or retrieved; damaged `.docx` recorded as `failed` while the run continues;
unchanged files skipped; edit re-indexes; deleted file pruned; cancel part-way then resume leaves no duplicate/orphan chunks;
repair/rebuild; index as a worker job; stale running job reclaimed; Restricted material filtered unless the cap is raised;
leave 2025 vs 2026 conflict surfaced; copies collapsed; unknown question → no answer without an LLM call; tabular numbers computed in code.

## 7. Behaviours worth demoing

- **Empty hits:** unknown question → "I couldn't find anything…" and no LLM call (cost 0).
- **Versions:** answer shows both values and a "Conflicting information found" block (added by code, not the model).
- **Copies:** `x.pdf` and `x-copy.pdf` count once; the copy is listed under `also_in`.
- **Boundary:** change `WORKSPACE_ROOTS`, restart → documents outside it stop answering immediately.
- **Crash recovery:** kill the worker mid-index, start it again after `JOB_LOCK_TIMEOUT_S` (or set it to 30 for the demo) — the job is requeued and resumes, skipping finished files.

## 7b. The single front door: `POST /v1/chat`

The product is one assistant, so users do not pick an endpoint. `POST /v1/chat` takes `{"message": "...", "conversation_id": null}`
and `assistants/router.py` chooses who does the work: calendar, tasks, notes, documents, research, tabular, personalised or chatbot
(`GET /v1/assistants` lists them). The response has the normal reply plus `route: {assistant, method, reason}`
(`method` = `explicit` | `llm` | `heuristic` | `default`), `sources` and `conflicts` for document answers, and `tool_calls` for actions.

```powershell
Invoke-RestMethod -Method Post -Headers $h -ContentType application/json http://127.0.0.1:8000/v1/chat `
  -Body '{"message":"What does the 2026 leave policy say about carry-over?"}'     # -> documents
Invoke-RestMethod -Method Post -Headers $h -ContentType application/json http://127.0.0.1:8000/v1/chat `
  -Body '{"message":"Add a task to renew my passport by Friday"}'                  # -> tasks
```

Pass `conversation_id` from the previous reply to keep a thread; recent turns are sent to the router so "and for 2025?" stays with the same assistant.
Pass `"assistant": "tabular"` to skip routing. If the router's LLM call fails, a keyword fallback picks the assistant, so routing never takes the product down.

**Rule for M7–M9:** every new capability (memory, mail, meetings, multi-agent workflows) is registered in `assistants/kinds.py::ASSISTANTS`
with a one-line `description`. The router menu is built from that registry, so `/v1/chat` keeps being the only door. M9 can replace the
single-choice router with a planner that chains several assistants for one request.

## 8. Known limits (also in `plans/M6-plan.md`)

- Contradictions: numeric/date facts only.
- No ANN index on vectors (exact scan is fast at this scale; add HNSW if the corpus grows large).
- Scanned/image-only PDFs and images yield no text (no OCR): recorded as `empty` / `unsupported` with a reason.
- No entity/knowledge graph: "who worked with whom on which project" is answered by the research assistant over several retrieval passes with citations, not by graph traversal (gap G15; revisit in M7).
- Quality score grades retrieval only, not the LLM's wording.

## 9. Close out

```powershell
git add -A; git commit -m "M6: knowledge and RAG"
git tag m6-rag
```

Then tick M6 in `docs/PROGRESS.md` once the DB tests pass on your machine.
