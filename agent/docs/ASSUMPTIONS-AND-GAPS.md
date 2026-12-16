# Assumptions and gaps

Fill a row whenever the brief is vague. Keep this file in the submission.

| ID | Milestone | Gap in brief | Decision | Why | Date |
|----|-----------|--------------|----------|-----|------|
| G1 | M1–M10 | SQLite only | PostgreSQL + pgvector via Docker | See `DEVIATIONS.md` | |
| G2 | M5 | Which LLM | Anthropic primary | Key already available; gateway still abstracts models | |
| G3 | M1 | Settings precedence | env / `.env` > `DATA_DIR/settings.json` > code defaults | Matches pydantic-settings source order we set; env always wins | 2026-12-15 |
| G4 | M1 | Hot-reload safe set | Safe: `log_level`, `default_model`, `fallback_model` via `reload_safe` / `apply_runtime_overrides`. Restart: DB_*, `api_token`, `anthropic_api_key`, `data_dir` | Changing DB/token mid-process is unsafe | 2026-12-15 |
| G5 | M2 | Concurrent write rule | Optimistic `version` column; update must match expected version or conflict | Avoid silent overwrite | 2026-12-15 |
| G6 | M2 | Retention defaults | Notes 730d, tasks 365d, messages 730d; configurable settings | Plain language: old data is removed after those windows | 2026-12-15 |
| G7 | M3 | Workspace boundary model | _fill: allowlist of roots; existence outside = deny_ | | |
| G8 | M4 | Missed job policy per kind | _fill_ | | |
| G9 | M6 | Hybrid + rerank recipe | Candidates: Postgres FTS (OR of query content words, `ts_rank_cd`) and pgvector cosine (MiniLM, 384-d), top `rag_candidates` each. Merge with Reciprocal Rank Fusion `1/(60+rank)` per list, plus `0.005 × term_coverage` tie-breaker. Keep a passage only if cosine ≥ `rag_min_similarity` **or** term coverage ≥ 0.6; otherwise "no answer" with no LLM call. Identical-text copies collapse into one passage; sibling versions (same `family_key`) of matched docs are added so contradictions are visible. | RRF needs no score calibration between the two retrievers; the threshold gate is what makes empty hits sensible. Each passage returns its ranks, similarity and coverage as the explanation. | 2026-12-16 |
| G11 | M6 | Embeddings (Anthropic has none) | Local `fastembed` running `sentence-transformers/all-MiniLM-L6-v2` (ONNX, 384-d, no API cost; multilingual MiniLM-L12 as the Hindi+English option); deterministic `HashEmbedder` for tests. Model name stored per chunk; changing model forces full re-embed. Chosen over BGE (Chinese-origin model family was ruled out by the user). | Keeps documents on the machine; zero cost, recorded as `cost=0.0` in observability. | 2026-12-16 |
| G12 | M6 | What is a "contradiction" | Same `family_key` (v1/v2, 2025/2026, `-copy`), different content hash, and both versions state different values for the same unit (days, %, $, dates). Byte-identical copies never conflict. Numeric/date facts only; paraphrased contradictions are not detected. | Explainable and testable; always shown in the answer, never auto-resolved. | 2026-12-16 |
| G13 | M6 | Boundary for knowledge | Reuses the M3 boundary: only folders inside `WORKSPACE_ROOTS` can be indexed (403 otherwise); names in `KNOWLEDGE_DENIED_DIRS` (accountant, journal, workspace-old) are skipped even inside a root; the boundary is re-checked at retrieval, so removing a root stops its documents answering; a caller (assistant) can be narrowed further with `within=` but never widened. Sensitivity from `documents-catalog.json`, capped by `RAG_MAX_SENSITIVITY` (default Confidential; unlabeled = Internal; unknown label = Restricted). | Matches M3 allowlist model; fail closed. | 2026-12-16 |
| G15 | M6 | "Who worked with whom, on what, when" (relations across documents) | No knowledge graph in M6. Answered by the research assistant: several retrieval passes + citations + conflict surfacing. Entity/graph extraction is a candidate for M7 (meeting trends). | Keeps M6 within the stated deliverables; the brief lists no graph in M6. | 2026-12-16 |
| G16 | M6 | Files that cannot be used (scanned image, `.xyz`, broken PDF, empty file) | Kept as rows with status `unsupported` / `failed` / `empty` and a reason; never silently dropped, never answer questions. No OCR. | The user can see what was skipped and why. | 2026-12-16 |
| G14 | M5–M9 | One product, many assistants | Single `POST /v1/chat`; `assistants/router.py` picks one assistant per message (explicit > LLM classifier with recent history > keyword fallback > chatbot). New assistants register in `ASSISTANTS` with a `description`. Multi-step plans across assistants come in M9. | Users never choose endpoints; routing failure must not break chat. Router call cost is added to the reply cost. | 2026-12-16 |
| G10 | M8 | PII token scheme | _fill_ | | |

Add rows as you go. Do not delete resolved rows; mark them decided.
