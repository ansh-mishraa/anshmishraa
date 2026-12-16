# Stack and layout

## Stack

| Layer | Choice |
|-------|--------|
| Language | Python 3.11+ |
| API | FastAPI + Uvicorn |
| Settings | pydantic-settings + `.env` + optional JSON overlays |
| DB | PostgreSQL 17 (Docker) |
| ORM | SQLAlchemy 2 async + asyncpg |
| Migrations | Alembic |
| Vectors | pgvector |
| Agents | LangChain + LangGraph |
| LLM | Anthropic via project gateway |
| Jobs | Postgres-backed queue + worker process |
| Tests | pytest + pytest-asyncio + httpx |

## Layout

```
src/app/
  settings.py
  paths.py
  logging_config.py
  observability.py
  db/
  api/
  services/
  jobs/
  llm/
  rag/
  agents/
  safety/
  workflows/
tests/
plans/
docs/
seed-data/
docker-compose.yml
```

## Request path (from M3)

```
HTTP → api/v1 → services → repositories/db → PostgreSQL
                ↘ observability
```

## Egress

```
agents → llm/gateway → Anthropic API
```

Nothing else should call the network.
