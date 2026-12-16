# M1 — run what is already built (uv)

Code is already in this repo. Full rebuild story: **[M1-FROM-SCRATCH.md](M1-FROM-SCRATCH.md)**.

## On your machine

```powershell
cd path\to\agent
$env:Path = "$env:USERPROFILE\.local\bin;$env:Path"

uv sync
copy .env.example .env
notepad .env
docker compose up -d db
uv run pytest -q
```

Expect **14 passed**.

Then tag when ready: `git tag m1-foundation`
