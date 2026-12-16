# Local Desktop Assistant

Backend and agent layer. M1 foundation uses **uv**.

## Quick start

```powershell
uv sync
copy .env.example .env
docker compose up -d db
uv run pytest -q
```

Full rebuild steps: see `M1-FROM-SCRATCH.md`.
