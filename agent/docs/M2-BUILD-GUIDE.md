# M2 — Data layer

**Builds on:** M1 settings, evolving models, observability  
**Before you code:** fill [plans/M2-plan.md](../plans/M2-plan.md)

Storage is **PostgreSQL** (not SQLite). See `DEVIATIONS.md`.

## Done when

Lasting store for tasks, events, notes, conversations, workflows, memory; migrations; DAL; link rules; FTS; history/restore; concurrency rule; retention; isolated tests.

## Steps

### 1. DB session

- [ ] `app/db/base.py`, `session.py` — async engine from settings
- [ ] Alembic init; env reads same settings
- [ ] First migration empty/smoke; `alembic upgrade head`

### 2. Domain tables

- [ ] Models: tasks, events (calendar), notes, conversations + messages, workflows, memory items
- [ ] Shared columns you need later: `id`, `created_at`, `updated_at`, `version` (or etag), optional `deleted_at`
- [ ] Migration; upgrade/downgrade both work

### 3. Data-access layer

- [ ] Repositories or equivalent; services/callers never embed raw SQL for common ops
- [ ] All DAL calls can record duration/status via observability

### 4. Relationships and deletes

- [ ] Document cascade vs restrict vs nullify in `ASSUMPTIONS-AND-GAPS.md`
- [ ] Test: delete project/parent → expected children gone or blocked

### 5. Full-text search

- [ ] Postgres `tsvector` + GIN on notes, tasks, messages (and generated columns or triggers)
- [ ] Search API on the DAL
- [ ] Test against loaded seed notes/tasks/conversations

### 6. Change history + restore

- [ ] History table(s) or event log per record
- [ ] Restore earlier state
- [ ] Observability entry on restore

### 7. Concurrent writers

- [ ] Pick rule (e.g. optimistic `version` + field-level merge); record in gaps G5
- [ ] Test two updates on same row

### 8. Retention

- [ ] Settings-driven TTL per entity kind
- [ ] Job or command that deletes expired rows safely (respect history rules)
- [ ] Plain-language explanation in plan or README section

### 9. Seed load (dev only)

- [ ] Loader for `seed-data/notes`, `tasks`, `calendar`, `conversations` into DB
- [ ] Loader never runs against production-like `DATA_DIR` without an explicit flag

### 10. Tests + close

- [ ] Tests use a separate DB name or transaction rollback; never real user volume
- [ ] Crash mid-write scenario (connection kill) → no silent corruption
- [ ] Tag `m2-data-layer`

## Seed probes

- `notes/notes.json`, `tasks/tasks.json`, `calendar/events.json`, `conversations/*`
- Near-duplicates and cross-links (task + note + meeting)

## Acceptance

| Deliverable | Evidence |
|-------------|----------|
| Lasting Postgres storage | models + migration |
| Schema change over time | alembic up/down |
| DAL | repos + tests |
| Link/delete rules | gap log + test |
| FTS | search tests |
| History + restore | tests |
| Concurrent writes | justified rule + test |
| Retention | settings + test |
| Safe tests | isolated DB |
