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
| G9 | M6 | Hybrid + rerank recipe | _fill_ | | |
| G10 | M8 | PII token scheme | _fill_ | | |

Add rows as you go. Do not delete resolved rows; mark them decided.
