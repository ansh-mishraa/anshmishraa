# M5 implementation guide — LLM gateway and first assistants

Step-by-step: what to install, which files to build (in order), what to run, and how to prove it works.
The assignment checklist lives in [M5-BUILD-GUIDE.md](M5-BUILD-GUIDE.md); this file is the hands-on version.

**Builds on:** M1 settings/observability, M2 conversations + Postgres, M3 services, M4 (optional).
**Branch:** `milestone/m5-llm`   **Tag when done:** `m5-llm-gateway`

---

## 0. What you end up with

```text
POST /v1/assistants/{chatbot|personalised|calendar|tasks}/chat
        │
        ▼
 assistants/*  ──(tools)──▶  services/calendar.py, services/tasks.py   (M3 boundary)
        │
        ▼
 llm/gateway.py  ── the ONLY place that talks to a model
   ├─ registry.py   models + prices + enabled flags
   ├─ providers.py  AnthropicProvider (LangChain) | FakeProvider (tests)
   ├─ context.py    short-term memory / truncation
   ├─ redact.py     scrub secrets + PII before storing
   └─ ledger.py     usage + cost rows  ──▶  llm_usage table
```

Rules the code enforces:

1. Every model call goes through `LLMGateway.complete()`.
2. `ANTHROPIC_API_KEY` is read from env only — never stored in the DB, logged, put in the ledger, or returned by the API.
3. Retries and fallback are **settings** (hot-reloadable), not constants.
4. CI never calls the real API — tests use `FakeProvider`.

---

## 1. Prerequisites

| Need | Check |
|------|-------|
| Python 3.12 + `uv` | `uv --version` |
| Docker Desktop **running** | `docker ps` (must not error) |
| Postgres container up | `docker compose up -d` then `docker ps` shows `app-postgres` healthy |
| Anthropic API key | https://console.anthropic.com → API keys |
| M1–M3 working | `uv run pytest tests/test_settings.py -q` passes |

Start Docker Desktop first. If `docker ps` says it cannot find `dockerDesktopLinuxEngine`, Docker is not running.

---

## 2. Install dependencies

```powershell
cd "C:\Users\Ansh Mishra\Desktop\test\agent"
git checkout -b milestone/m5-llm          # skip if the branch already exists

uv add langchain-anthropic langchain-core
uv sync
```

`pyproject.toml` should now list `langchain-anthropic` and `langchain-core`. Everything else (`httpx`, `pytest-asyncio`, `asyncpg`, `alembic`, `psycopg2-binary`, `python-dateutil`) came from earlier milestones.

---

## 3. Configure `.env`

Edit `agent\.env` (never commit it). Add or confirm:

```dotenv
# --- from M1/M2 ---
APP_DB_HOST=127.0.0.1
APP_DB_PORT=5432
APP_DB_NAME=app_dev
APP_DB_USER=app_user
APP_DB_PASSWORD=<your local db password>
API_TOKEN=<any long random string>
DATA_DIR=./data

# --- M5 ---
ANTHROPIC_API_KEY=sk-ant-xxxxxxxx
DEFAULT_MODEL=claude-sonnet-4-5
FALLBACK_MODEL=claude-haiku-4-5

# optional tuning (defaults shown)
LLM_MAX_RETRIES=2
LLM_RETRY_WAIT_MS=500
LLM_FALLBACK_ORDER=
LLM_FALLBACK_ON=rate_limit,timeout,overloaded,server_error,unavailable
LLM_CONTEXT_MAX_CHARS=12000
```

Add the same `LLM_*` keys (blank/default) to `.env.example` so other machines know they exist. **Never put a real key in `.env.example`.**

---

## 4. Files to build, in order

Build top to bottom. Each step lists the file, what it must contain, and a quick check.

### 4.1 Settings — `src/app/settings.py` (edit)

Add fields to `Settings`:

```python
llm_max_retries: int = 2
llm_retry_wait_ms: int = 500
llm_fallback_order: str = ""          # comma-separated model ids
llm_fallback_on: str = "rate_limit,timeout,overloaded,server_error,unavailable"
llm_context_max_chars: int = 12000
```

Add all five names to `SAFE_RELOAD_FIELDS` so they can change without a restart.
`ANTHROPIC_API_KEY` stays in `RESTART_REQUIRED_FIELDS` and `secret_values()` (already there from M1).

Check: `uv run pytest tests/test_settings.py -q`

### 4.2 Errors — `src/app/errors.py` (edit)

Already has `AppError`, `NotFoundError`, `ConflictError`. Make sure `ValidationAppError(AppError)` exists (used by tools).

### 4.3 `src/app/llm/__init__.py` (new)

One-line docstring. Makes `llm` a package.

### 4.4 `src/app/llm/types.py` (new)

| Name | Purpose |
|------|---------|
| `ChatMessage(role, content)` | frozen dataclass; role is `system`/`user`/`assistant` |
| `ProviderResponse(text, input_tokens, output_tokens)` | what a provider returns |
| `LLMResult(...)` | text, `model_id`, tokens, `cost_usd`, `fallbacks_used`, `attempts` |
| `ProviderError(AppError)` | has `.kind` (`rate_limit`, `timeout`, `overloaded`, `server_error`, `auth`, `bad_request`, `unavailable`) |
| `ModelBlockedError(AppError)` | unknown/disabled model |
| `AttemptRecord` | model_id, attempt, error_kind, message |
| `FallbackExhaustedError(AppError)` | holds `.tried: list[AttemptRecord]`; message lists every try |

### 4.5 `src/app/llm/registry.py` (new)

- `ModelSpec`: `provider`, `model_id`, `enabled`, `input_per_mtok`, `output_per_mtok` (USD per 1M tokens), `tier`; method `cost(input_tokens, output_tokens)`.
- `DEFAULT_MODELS`: haiku (enabled), sonnet (enabled), opus (disabled).
- `ModelRegistry`: `list()`, `get()`, `has()`, `set_enabled()`.
- `get_registry()` / `reset_registry()` singleton helpers.

> Check current prices and exact model ids in the Anthropic docs and edit `DEFAULT_MODELS` if they differ. Wrong ids are the #1 cause of a failing smoke test.

### 4.6 `src/app/llm/redact.py` (new)

`redact_text(text, secrets=(), pii=True)` — replaces configured secrets, `sk-ant-…`/`sk-…`/`AKIA…` patterns, emails and long digit runs (card-like numbers). The ledger stores only redacted text.

### 4.7 `src/app/llm/providers.py` (new)

- `Provider` protocol: `async complete(*, model_id, messages, max_tokens) -> ProviderResponse`.
- `classify_exception(exc)` → coarse kind (`429`→`rate_limit`, timeout, `529`/overloaded, auth, bad_request, 404→`unavailable`, else `server_error`).
- `AnthropicProvider`: imports `ChatAnthropic` lazily, reads the key via `get_settings().require_anthropic_api_key()`, `max_retries=0` (retries belong to the gateway), converts messages, and **re-raises as `ProviderError(type(exc).__name__, kind=…)`** — never forwards the SDK message (it could contain the key).
- `FakeProvider(script)`: pops scripted `ProviderResponse` / `ProviderError`; records `.calls`. Default reply `"ok"`.

### 4.8 `src/app/llm/ledger.py` (new)

- `UsageEntry` dataclass (run_id, purpose, model_id, requested_model, redacted input/output, tokens, cost, success, error_kind, fallbacks, attempts).
- `Ledger` protocol: `record(entry)`, `total_cost()`.
- `InMemoryLedger` (tests, smoke without DB).
- `DbLedger(session)`: writes `LlmUsage`, `total_cost()` = `SUM(cost_usd)`, `recent(limit)`.

### 4.9 `src/app/db/models/llm_usage.py` (new) + exports

Table `llm_usage`: `run_id`, `purpose`, `model_id`, `requested_model`, `input_text`, `output_text`, `input_tokens`, `output_tokens`, `cost_usd`, `success`, `error_kind`, `fallbacks_json` (JSONB), `attempts`, plus `TimestampMixin`.

Then:
- `src/app/db/models/__init__.py` → import and export `LlmUsage`.
- `alembic/env.py` → add `LlmUsage` to the model import list (otherwise autogenerate misses the table).

### 4.10 `src/app/llm/gateway.py` (new) — the core

Contents:

```text
check_default_model_change(registry, current=, new=) -> ModelChangeCheck(allowed, warnings, reason)
    unknown model            -> blocked
    disabled model           -> blocked
    price >= 2x or higher tier -> allowed + warning

class LLMGateway(provider=None, registry=None, ledger=None, settings_fn=get_settings, sleep=asyncio.sleep)
    fallback_chain(primary)  -> [primary] + LLM_FALLBACK_ORDER (or FALLBACK_MODEL), enabled + known only
    complete(messages, model=None, purpose="chat", max_tokens=1024) -> LLMResult
```

`complete()` algorithm:

1. `requested = model or DEFAULT_MODEL`; if unknown/disabled → `ModelBlockedError`.
2. For each model in the chain, try up to `LLM_MAX_RETRIES + 1` times.
3. On `ProviderError`: if `kind` is **not** in `LLM_FALLBACK_ON` (e.g. `auth`) → record failure and raise immediately. Otherwise wait `LLM_RETRY_WAIT_MS` and retry, then move to the next model.
4. On success: compute cost from the registry, write the ledger row, return `LLMResult`.
5. If everything fails → record `error_kind="exhausted"` and raise `FallbackExhaustedError(tried)`.
6. Every call also writes an observability record (`llm.call`) with cost and attempts (ties the ledger to the M1 run id).

`settings_fn` and `sleep` are injectable so tests are instant and can tune settings.

### 4.11 `src/app/llm/context.py` (new) — short-term memory

`build_context(messages, max_chars)`:
- Under budget → unchanged.
- Otherwise keep all `system` messages, **pin commitment-like messages** (promise, remind, every…, by Friday, deadline, birthday, allergy, "need to"…), fill remaining budget with the most recent turns, and replace dropped runs with `[N earlier messages omitted for length]`.

This is the Diego scenario: an early promise must survive a long chat.

### 4.12 Assistants — `src/app/assistants/` (new package)

**`base.py`**
- `parse_action(text)` → `(clean_text, action|None)` for one line `ACTION {"tool": "...", "args": {...}}`.
- `BaseAssistant(session, gateway)` with `system_prompt()`, `tools()`, and `chat(text, conversation_id=None)`:
  load history from `messages` → store user turn → `build_context` → `gateway.complete` → run at most one tool → store assistant turn → return `AssistantReply`.
- Unknown tool names are refused; they never execute.

**`kinds.py`**
| Class | Data access |
|-------|-------------|
| `ChatbotAssistant` | none |
| `PersonalisedAssistant` | reads `memory_items` keys `profile` / `personas` (seeded from `profile/*.json`); optional `persona_id` |
| `CalendarAssistant` | `CalendarService.list_between`, `.create` only |
| `TaskAssistant` | `TaskService.search`, `.create`, `.update` only |
| `ASSISTANTS` dict | name → class |

**`__init__.py`** exports `ASSISTANTS`.

> Tools call **services**, not repositories or raw SQL. That keeps M3's validation, versioning and hooks in force.

### 4.13 Schemas — `src/app/schemas/llm.py` (new)

`ModelRead`, `DefaultModelUpdate`, `DefaultModelResult(default_model, warnings)`, `UsageRead`, `UsageSummary(total_cost_usd, recent)`, `ChatRequest(message, conversation_id, persona_id)`, `ChatResponse`.

### 4.14 API — `src/app/api/v1/llm.py` (new) + wiring

| Route | Purpose |
|-------|---------|
| `GET /v1/llm/models` | models, prices, `is_default`, `is_fallback` |
| `PUT /v1/llm/default` | change default; 409 if blocked, returns warnings |
| `GET /v1/llm/usage` | total cost + recent calls |
| `POST /v1/assistants/{kind}/chat` | run an assistant |

`get_gateway(db)` builds `LLMGateway(ledger=DbLedger(db))` — override it with `app.dependency_overrides` in API tests.

Wire it:
- `src/app/api/v1/router.py` → `api_v1.include_router(llm.router)`
- `src/app/api/errors.py` → handlers: `ModelBlockedError`→409, `FallbackExhaustedError`→502 with a `tried` list, `ProviderError`→502 (kind only, no provider text)
- `src/app/main.py` → version `0.5.0`

### 4.15 Smoke script — `src/app/llm/smoke.py` (new)

`uv run python -m app.llm.smoke [--db] [--model ID]` makes one tiny real call and prints model, reply, tokens, cost, fallbacks, ledger total. Never prints the key.

---

## 5. Run order

### 5.1 Database + migration

```powershell
docker compose up -d
docker ps                                   # app-postgres should be "healthy"

uv run alembic revision --autogenerate -m "m5_llm_usage"
```

Open the new file in `alembic/versions/`. It must create `llm_usage`. (If M4 tables were never migrated it will also create `jobs`, `job_attempts`, `scheduled_jobs`, `upload_sessions` — that is fine.) If the file body is just `pass`, `env.py` is not importing the models; fix section 4.9 and regenerate.

```powershell
uv run alembic upgrade head
```

### 5.2 Offline tests (no network, no key)

```powershell
uv run pytest tests/test_llm_m5.py -q          # gateway, fallback, cost, key safety, context
uv run pytest tests/test_assistants_m5.py -q   # assistants (needs Postgres; skips if DB is down)
uv run pytest -q                               # everything
```

Expected: all `test_llm_m5.py` pass without Docker. `test_assistants_m5.py` and other DB tests pass once Postgres is up.

### 5.3 Live smoke (once, uses your key)

```powershell
uv run python -m app.llm.smoke                  # in-memory ledger
uv run python -m app.llm.smoke --db             # also writes a llm_usage row
uv run python -m app.llm.smoke --model claude-haiku-4-5   # cheapest
```

Expected output shape:

```text
model:     claude-sonnet-4-5
reply:     Hello! I'm Claude, from Anthropic.
tokens:    28 in / 14 out
cost:      $0.000294
fallbacks: none (attempts=1)
ledger total: $0.000294 (llm_usage table)
```

Verify the row: `docker exec -it app-postgres psql -U app_user -d app_dev -c "select model_id, cost_usd, success from llm_usage order by created_at desc limit 3;"`

### 5.4 API demo

Terminal A:

```powershell
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Terminal B (replace the token with your `API_TOKEN`):

```powershell
$h = @{ Authorization = "Bearer <API_TOKEN>"; "Content-Type" = "application/json" }

# models + prices
Invoke-RestMethod http://127.0.0.1:8000/v1/llm/models -Headers $h

# blocked change (opus is disabled) -> 409
Invoke-RestMethod -Method Put http://127.0.0.1:8000/v1/llm/default -Headers $h -Body '{"model_id":"claude-opus-4-1"}'

# chat
Invoke-RestMethod -Method Post http://127.0.0.1:8000/v1/assistants/chatbot/chat -Headers $h -Body '{"message":"Hi, who are you?"}'

# task assistant (creates a task through TaskService)
Invoke-RestMethod -Method Post http://127.0.0.1:8000/v1/assistants/tasks/chat -Headers $h -Body '{"message":"Add a task: call Priya about the connector plan"}'

# usage + total cost
Invoke-RestMethod http://127.0.0.1:8000/v1/llm/usage -Headers $h
```

Open http://127.0.0.1:8000/docs for the interactive version (use **Authorize** with the bearer token).

---

## 6. Acceptance checklist

| Deliverable | Evidence |
|-------------|----------|
| Single gateway | only `llm/providers.py` imports `langchain_anthropic`; `grep -r "langchain_anthropic" src` shows that one file |
| Key is env-only | `test_key_never_in_ledger_or_logs`, `test_models_endpoint_never_returns_key` |
| Models + prices listed | `GET /v1/llm/models` |
| Default-change checks | `test_default_model_change_blocks_and_warns` |
| Retry then fallback | `test_retry_then_fallback` |
| User-tunable fallback | `test_fallback_order_is_user_tunable` |
| Exhausted error shows what was tried | `test_exhausted_reports_what_was_tried` |
| Usage + cost total | `test_success_costs_and_ledger`, `GET /v1/llm/usage` |
| Four assistants via services | `tests/test_assistants_m5.py` |
| Early commitments survive truncation | `test_context_keeps_early_commitments` |
| No live LLM in CI | tests only use `FakeProvider` |

---

## 7. Troubleshooting

| Symptom | Cause / fix |
|---------|-------------|
| `error during connect … dockerDesktopLinuxEngine` | Docker Desktop is not running — start it |
| `ConnectionRefusedError [WinError 1225]` in tests | Postgres not up: `docker compose up -d` |
| `ANTHROPIC_API_KEY is missing` | key not in `agent\.env`, or you edited `.env.example` instead |
| Smoke: `not_found` / falls back to haiku | model id not available to your key — edit `DEFAULT_MODELS` in `registry.py` and `DEFAULT_MODEL` in `.env` |
| Smoke: `auth` error | wrong/revoked key; no retry or fallback happens by design |
| `FallbackExhaustedError` (502) | read the `tried` list in the response; usually network or rate limits |
| Alembic file is only `pass` | `alembic/env.py` is missing the model imports (section 4.9) |
| `IndentationError` in `settings.py` | file indentation got corrupted; keep class fields at 4 spaces, then re-run tests |
| `PUT /v1/llm/default` returns 409 | model unknown or disabled in the registry (opus ships disabled) |

---

## 8. Close M5

```powershell
uv run pytest -q
git add -A
git commit -m "M5: LLM gateway, registry, ledger, assistants, context"
git tag m5-llm-gateway
```

Then tick the boxes in [../plans/M5-plan.md](../plans/M5-plan.md) and update the M5 row in [PROGRESS.md](PROGRESS.md).

**Next:** M6 — knowledge and RAG (documents → chunks → pgvector embeddings + Postgres FTS).
