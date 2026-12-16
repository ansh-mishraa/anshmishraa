# M1 from scratch (uv) — exact process

This is how M1 was rebuilt. Follow the same order on a clean machine.

## 0. Install uv (once)

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
$env:Path = "C:\Users\Ansh Mishra\.local\bin;$env:Path"
uv --version
```

## 1. Create the project with uv

```powershell
cd C:\Users\Ansh Mishra\Desktop\test
uv init local-desktop-assistant --package --name local-desktop-assistant --python 3.12 --build-backend hatch --vcs none --description "Local Desktop Assistant backend and agent layer"
cd local-desktop-assistant
```

uv creates:

- `pyproject.toml`
- `.python-version`
- `src/local_desktop_assistant/` (default package name)

## 2. Use package name `app` (imports stay `from app...`)

```powershell
Remove-Item -Recurse -Force .\src\local_desktop_assistant
New-Item -ItemType Directory -Force -Path .\src\app, .\tests | Out-Null
```

Edit `pyproject.toml`:

- remove `[project.scripts]` if present
- add:

```toml
[tool.hatch.build.targets.wheel]
packages = ["src/app"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
testpaths = ["tests"]

[tool.ruff]
line-length = 100
target-version = "py312"
```

Keep a `README.md` (hatch needs it if `readme = "README.md"` is set).

## 3. Add dependencies with uv

```powershell
uv add pydantic pydantic-settings python-dotenv
uv add --dev pytest pytest-asyncio ruff
uv sync
```

This creates `.venv` and `uv.lock`.

## 4. Add Docker (Postgres + pgvector)

Create in project root:

- `Dockerfile.postgres`
- `Dockerfile.postgres.fallback` (optional)
- `init-vector.sql` → `CREATE EXTENSION IF NOT EXISTS vector;`
- `docker-compose.yml` (service `db`, port bound to `127.0.0.1`)
- `.env.example` / `.env` (never commit `.env`)
- update `.gitignore` for `.env`, `data/`, `.venv/`

```powershell
copy .env.example .env
docker compose up -d db
```

## 5. Add M1 application modules

Create these files under `src/app/`:

| File | Role |
|------|------|
| `__init__.py` | exports |
| `errors.py` | clear errors |
| `settings.py` | multi-source settings + hot-reload |
| `paths.py` | `DATA_DIR` layout |
| `logging_config.py` | secret-safe logging |
| `observability.py` | per-run JSONL records |

## 6. Add tests

Create under `tests/`:

- `conftest.py`
- `test_settings.py`
- `test_paths.py`
- `test_logging.py`
- `test_observability.py`

## 7. Run

```powershell
uv sync
uv run pytest -q
```

Expect: **14 passed**.

## Day-to-day commands

| Task | Command |
|------|---------|
| Install / sync lockfile | `uv sync` |
| Run tests | `uv run pytest -q` |
| Run a module | `uv run python -c "..."` |
| Add a dep | `uv add package-name` |
| Add a dev dep | `uv add --dev package-name` |
| Start DB | `docker compose up -d db` |

## Settings rules (M1)

- Precedence: env / `.env` > `DATA_DIR/settings.json` > defaults
- Hot-reload safe: `log_level`, `default_model`, `fallback_model`
- Restart required: DB_*, `api_token`, `anthropic_api_key`, `data_dir`
