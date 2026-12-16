# Current state — M1 complete (uv)

Rebuilt from scratch with:

```text
uv init --package --build-backend hatch
uv add pydantic pydantic-settings python-dotenv
uv add --dev pytest pytest-asyncio ruff
```

Package import path: `app` (`src/app/`).

| Piece | Status |
|-------|--------|
| `uv.lock` + `pyproject.toml` (hatch) | done |
| settings / paths / logging / observability | done |
| tests (14) | green |
| Docker Postgres + pgvector | templates in repo |

See **M1-FROM-SCRATCH.md** for the exact step-by-step process.
