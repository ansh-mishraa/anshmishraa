# M1 — Foundation and Python core

**Builds on:** nothing  
**Before you code:** fill [plans/M1-plan.md](../plans/M1-plan.md)

You already have `settings.py`, `paths.py`, `logging_config.py`, `observability.py`, and Docker DB. Finish gaps; do not rewrite them.

## Done when

- Reproducible install from README
- Multi-source settings + precedence written down + bad value errors
- Hot-reload rules (safe vs restart-required)
- Choosable data location
- Safe logging + run-scoped observability on disk
- Pytest suite offline

## Steps

### 1. Overlay code

- [ ] Copy existing `app/*.py` into `src/app/`
- [ ] `pip install -e ".[dev]"`
- [ ] Confirm `import app.settings` works

### 2. Secrets and ignore

- [ ] `.env` from `.env.example` (never commit `.env`)
- [ ] Confirm `.gitignore` covers `.env`, `data/`, observability folders, `__pycache__`

### 3. Settings contract

- [ ] Write precedence in `ASSUMPTIONS-AND-GAPS.md` (G3), e.g. env > user settings file under `DATA_DIR` > defaults
- [ ] Invalid type/value → clear error (no stack dump as the only message)
- [ ] Missing `APP_DB_PASSWORD` when connecting → clear error
- [ ] Reserve clear error for missing `ANTHROPIC_API_KEY` when LLM is invoked (can be stub until M5)

### 4. Hot-reload

- [ ] List safe-to-reload keys (e.g. `LOG_LEVEL`, retention knobs) vs restart-required (e.g. DB URL, bind host)
- [ ] Implement reload for the safe set without process restart
- [ ] Document in `plans/M1-plan.md`

### 5. Paths

- [ ] `DATA_DIR` (or equivalent) creates dirs as needed
- [ ] Move data dir → app still finds notes/obs after settings update (Priya scenario)

### 6. Logging

- [ ] Redact `API_TOKEN`, `ANTHROPIC_API_KEY`, DB password if they appear in log messages
- [ ] Probe with `seed-data/samples/text-snippets-mixed.txt` style odd characters (after seed copy)

### 7. Observability

- [ ] One global recorder used project-wide
- [ ] Each run: unique id; folder layout under data dir; timestamp; duration; status; cost field when present
- [ ] No secrets in stored entries
- [ ] README or `CURRENT-STATE.md` points newcomers at the obs folder

### 8. Docker check

- [ ] `docker compose up -d db`
- [ ] Healthcheck green
- [ ] `vector` extension present

### 9. Tests

- [ ] `tests/test_settings.py` — precedence and bad value
- [ ] `tests/test_paths.py` — custom data dir
- [ ] `tests/test_logging.py` — redaction
- [ ] `tests/test_observability.py` — same run id groups entries
- [ ] `pytest` green with no network

### 10. Close M1

- [ ] Finish `plans/M1-plan.md`
- [ ] Update `docs/PROGRESS.md`
- [ ] Commit; tag `m1-foundation`

## Seed probes

- `profile/settings-profiles.json`, `settings-utterances.txt`
- `samples/text-snippets-mixed.txt`
- Treat any key-like seed strings as secret in logs

## Acceptance (brief)

| Deliverable | Evidence |
|-------------|----------|
| Reproducible setup + secrets policy | README + `.gitignore` |
| Multi-source settings + errors | tests + gap G3 |
| Hot-reload rules | docs + test |
| Local data location | paths test |
| Safe logging | redaction test |
| Observability system | obs test + folder |
| Initial test suite | `pytest` |
