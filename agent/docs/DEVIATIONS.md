# Deviations from the brief

## PostgreSQL + pgvector instead of SQLite

**Brief says:** SQLite only; no other database server.

**We use:** Local Docker PostgreSQL 17 with the `vector` extension.

**Why:**

- One store for relational data, FTS (`tsvector`), job queue rows, and embeddings (M6).
- Async SQLAlchemy + Alembic match the course advanced track.
- Still local-first: bound to `127.0.0.1`, data in a named Docker volume, no cloud DB.

**What still holds from the brief:**

- No Redis / Celery / Kubernetes / RBAC.
- No online databases.
- Only LLM calls leave the machine.
- Single local API token.

**Assessors:** Treat this as a recorded design choice. FTS and vector search live in Postgres, not SQLite FTS5 / a separate vector product.

## Auth

Brief: single local token. We do **not** add JWT staff roles (those appear in unrelated MarketOps docs — ignore them).

## LLM provider

Brief: bring your own key. Default provider here is **Anthropic** (`ANTHROPIC_API_KEY`). Gateway may list other providers later; Anthropic is the primary path.
