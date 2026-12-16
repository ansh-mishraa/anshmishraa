# M7 plan — LangGraph assistants and memory

## Risks

- A model call can fail halfway through a run (rate limit, timeout, junk JSON). Mitigation: every step is saved to Postgres as it finishes; temporary failures are retried (3 tries, backoff) and then the run pauses as `interrupted` and can be resumed; permanent failures end the run as `failed` with a reason.
- A model can invent a promise nobody made. Mitigation: every decision/commitment must carry an exact quote; the code checks the quote exists in the transcript, takes the *speaker from the quote's turn* (not the model), asks for a correction at most twice, then drops what is still unsupported and says so.
- Transcripts, emails and documents are untrusted text. Mitigation: wrapped in `<untrusted>` tags with a standing rule; the email graph has no tool that can send or change anything; injection attempts are reported as flags.
- Running the same job twice must not duplicate tasks. Mitigation: run identity = hash of the input; commitments have a fingerprint (unique); one task per commitment; re-applying a meeting is a no-op.
- Memory can get wrong or creepy. Mitigation: confidence decays, conflicts are never silently resolved, sensitive details are never stored, the user can list/correct/pin/forget (with "never learn this again"), and `why` explains any belief.
- New tables need an Alembic migration (see implementation guide) and the DB tests need Docker.

## Assumptions

- LangGraph is the graph runtime; checkpoints are stored in **our own Postgres table** (`agent_checkpoints`) through a small `DurableSaver`, not LangGraph's psycopg saver (that needs a psycopg3 async loop which breaks on Windows). `InMemorySaver` is used only by offline tests.
- One run = one checkpoint thread. Replay/branch copy the thread up to the chosen step into a new thread, so the original run is never touched.
- Meeting series and date come from the seed file name (`mt04-beacon-weekly-sync-2026-03-06.txt`) or a `Meeting:`/`Date:` header; otherwise the title is the series.
- Brand rules: defaults < `seed/brand/*` < `DATA_DIR/brand.json` (the user's file always wins).
- Memory never stores bank, address, phone, medical or similar details (same detector the email assistant uses).

## Gaps in the brief

- "Partial failure rules" were not defined: we decided *optional* parallel branches (summary, decisions, topics) may fail and the run ends `partial` with the failed parts listed; the *required* branch (commitments) pauses the whole run for a retry. Finished branches are never re-run.
- "Self-critique limits" not defined: `AGENT_MAX_REVISIONS` (default 2). At the cap the code fixes or drops what is still wrong and records a warning; it never loops on.
- "Temporary vs permanent" not defined: rate limit/timeout/overload/bad JSON = temporary; bad input, auth, blocked model, missing file = permanent.
- "Decay" not defined: half-life `MEMORY_HALF_LIFE_DAYS` (90) since last confirmation; pinned facts never fade; below `MEMORY_MIN_CONFIDENCE` a fact is expired by `consolidate`.
- "Resolve conflicts" for memory: a new fact replaces an old one only if clearly stronger (`MEMORY_CONFLICT_GAP`, 0.2) and the old one is not pinned; otherwise both are kept flagged and neither is used until the user chooses.
- Sending email is out of scope by design (prepare only).

## Done when

- [x] Meeting notes analyzer → tasks + speakers + trends + commitments
- [x] Presentation → single HTML artifact, templates, brand, charts/images
- [x] Email assistant prepares only
- [x] Interruptible runs: examine, resume, replay, branch, compare
- [x] Parallel steps + partial failure rules; self-critique limits
- [x] Long-term memory with cleanup, provenance, confidence, “why”
- [x] Progress feed; temp vs permanent failure handling
- [x] Offline tests with a fake LLM (`tests/test_agents_*_m7.py`, `tests/test_memory_m7.py`)
- [ ] Self-verified with Docker (`tests/test_agents_db_m7.py`) + Alembic migration generated
- [ ] Tag `m7-assistants-memory`
