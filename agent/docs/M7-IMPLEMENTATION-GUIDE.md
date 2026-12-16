# M7 implementation guide — agents, durable runs, memory

What was built, where it lives, how to run it, and how to check it. Everything below goes through the M5 gateway, the M3 services and the M4 job queue; nothing bypasses them.

## 1. One product, one front door

`POST /v1/chat` routes each message (explicit > LLM classifier > keywords > chatbot). M7 adds four assistants to `ASSISTANTS` (`assistants/agents.py`):

| Assistant | What a chat message does |
|-----------|--------------------------|
| `meetings` | pasted transcript (3+ `Name: words` lines) or a transcript file name → runs the meeting graph; no transcript → lists open commitments |
| `presentations` | "make a 6 slide deck about …" → runs the presentation graph, replies with an outline and the HTML link |
| `email` | email text (optionally `instructions` + `---` + email) → summary, flags, reply draft (never sent) |
| `memory` | "remember that…", "what do you remember about me", "forget…", "why do you think…" |

The chat reply carries `run_id` when a durable run did the work, so you can open `/v1/agents/runs/{run_id}`. The chat assistants and `/v1/agents/...` call the same `RunManager`, so they always agree.

Every assistant that uses the base chat flow (chatbot, personalised, calendar, tasks, notes) now gets the few **relevant memories** appended to its system prompt (`MEMORY_INJECT`). `MEMORY_AUTO_LEARN=true` also learns from each user message (one extra model call).

## 2. Layout

```
src/app/agents/
  common.py        errors (temporary/permanent), retry policy, untrusted-text wrapper, AgentLLM, run_branch
  checkpoint.py    DurableSaver (LangGraph saver that persists every step to Postgres) + stores
  spec.py          GraphSpec: how a kind is built, validated, summarised
  registry.py      kinds: meeting, presentation, email
  meetings.py      parse, ground quotes, reconcile commitments, trends, the graph
  presentations.py brand rules, lint/autofix, templates, SVG charts, HTML render, the graph
  email.py         inspect (injection/sensitive), draft checks, the graph
  memory.py        MemoryService (merge, conflict, decay, why, forget)
  stores.py        DbMeetingStore, DbMemoryStore
services/runs.py   RunManager: start/resume/cancel/replay/branch/compare/events/state/history
db/models/agents.py agent_runs, agent_run_events, agent_checkpoints, meetings, commitments, memory_facts, memory_blocks
api/v1/agents.py, api/v1/memory.py
jobs/handlers.py   handle_agent_run  (job kind `agent_run`, policy run_late)
```

## 3. Durable runs

* One run = one checkpoint **thread**. After every step the whole thread is saved in `agent_checkpoints` (Postgres). A restart loses nothing: `resume` continues from the last saved step. In a parallel step only the branch that failed runs again.
* Status: `queued → running → succeeded | partial | interrupted | failed`. `interrupted` = temporary failure or you pressed cancel (resumable). `partial` = finished, but an optional part failed (`failed_parts` lists it).
* `wait=false` queues an `agent_run` job; the worker runs it and re-queues itself on temporary failures (job backoff). `wait=true` (default) runs inside the request.
* Idempotency: the run key is a hash of the input, so the same transcript returns the first run (`reused: true`). `force=true` runs again, but commitments/tasks are keyed by fingerprint so nothing is duplicated.
* Examine: `GET /v1/agents/runs/{id}/state` and `/history` (every saved step with a `checkpoint_id`).
* Replay: `POST /runs/{id}/replay {checkpoint_id}` – a new run re-executes from that step.
* Branch: `POST /runs/{id}/branch {checkpoint_id, patch}` – same, with one allowed change (`presentation`: `template`, `slide_count`, `audience`; `email`: `tone`, `instructions`).
* Compare: `GET /v1/agents/compare?a=…&b=…` – result key by key with `same`, text diffs, list `only_in_a/only_in_b`.
* Progress: events are stored (`GET /runs/{id}/events?after=N`), streamed as SSE (`GET /runs/{id}/stream`, works across processes), and also published on the M4 bus (`/v1/progress?topic=run:<id>`).

## 4. Meetings

`POST /v1/agents/meetings/analyze {transcript | source}` (`source` = a file name in `DATA_DIR/seed/meeting-transcripts/`).

Graph: parse → (summary ∥ decisions ∥ **commitments** ∥ topics) → verify ⇄ revise (cap) → persist → trends.

* Each decision/commitment needs an exact quote; the **speaker comes from the quote's turn**.
* Commitments are reconciled with open ones: `created`, `restated` (counts toward "slipping"), `reassigned`, `closed` (task marked done), `unmatched_completion`. Vague promises ("I'll sort that") are kept and flagged `needs_clarification`.
* One task per commitment through `TaskService`; re-running the same transcript changes nothing.
* Trends across the series: recurring topics, slipping and overdue commitments, close rate, open per owner. Also `GET /v1/agents/meetings/trends`, `/meetings`, `/meetings/commitments`, `POST /meetings/commitments/{id}/close`.

## 5. Presentations

`POST /v1/agents/presentations {topic | source_text | source_path, template, slide_count, chart_data}`; file at `GET /v1/agents/presentations/{run_id}/html` (served only from `DATA_DIR/artifacts`, with a locked-down CSP).

* Brand: defaults < `seed/brand/lumora-brand-guidelines.md` (+ logo) < `DATA_DIR/brand.json`.
* Templates layer by inheritance (`base` ← `corporate` ← `talk`; `minimal`).
* Self-check lints the outline (max slides/bullets, bullet length, sentence-case titles, forbidden words, chart data); at the cap it auto-fixes and lists what it cut.
* Output is one HTML file: inline CSS, inline SVG charts/cover art, no external references (`is_self_contained` is enforced before writing).

## 6. Email

`POST /v1/agents/email/assist {message | source, instructions, tone}`. The graph has no send/forward/delete tool. It reports injection attempts and sensitive details (masked), keeps them out of the draft, forbids claiming an action was done, and scrubs at the revision cap. Result always has `prepared_only: true`.

## 7. Memory

API under `/v1/memory` (list, add, learn, correct `PATCH`, pin/unpin, confirm, resolve a conflict, `DELETE` with "never learn again", `GET /{id}/why`, `consolidate`). Rules are in `agents/memory.py` (module docstring) and in `plans/M7-plan.md`.

## 8. Settings

`AGENT_MAX_REVISIONS`, `AGENT_NODE_RETRIES`, `AGENT_RETRY_WAIT_MS`, `MEMORY_HALF_LIFE_DAYS`, `MEMORY_MIN_CONFIDENCE`, `MEMORY_CONFLICT_GAP`, `MEMORY_INJECT`, `MEMORY_AUTO_LEARN` (all in `.env.example`).

## 9. Do this on the machine with Docker

1. `uv sync`
2. New tables: `uv run alembic revision --autogenerate -m "m7 agents and memory"`, check it creates `agent_runs, agent_run_events, agent_checkpoints, meetings, commitments, memory_facts, memory_blocks`, then `uv run alembic upgrade head`.
3. `uv run pytest tests -q` — offline M7 tests run anywhere; `tests/test_agents_db_m7.py` needs Postgres.
4. Try it (token header `Authorization: Bearer <API_TOKEN>`):
   * `POST /v1/chat` with a transcript pasted, or `{"message": "analyse mt04-beacon-weekly-sync-2026-03-06.txt"}`
   * run it again → same run, no new tasks (`GET /v1/tasks`)
   * `GET /v1/agents/runs/{run_id}/history` → pick a checkpoint → `POST …/replay` → `GET /v1/agents/compare?a=&b=`
   * stop the server mid-run (use `wait=false` + worker), start it again → `POST …/resume`
   * `POST /v1/chat {"message": "remember that I prefer short answers"}` then `GET /v1/memory` and `GET /v1/memory/{id}/why`
5. Tag when satisfied: `git tag m7-assistants-memory`.
