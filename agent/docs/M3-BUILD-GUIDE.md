# M3 — Service layer and local API

**Builds on:** M1 observability/settings; M2 history, search, concurrency, retention  
**Before you code:** fill [plans/M3-plan.md](../plans/M3-plan.md)

## Done when

Services for calendar/tasks/notes/files; FastAPI with docs; token auth; workspace boundary; optimistic concurrency + idempotency; recurrence+TZ; rate/size limits; API versions; hooks; request obs; offline API tests.

## Steps

### 1. App shell

- [ ] `app/main.py` — FastAPI app
- [ ] Health route
- [ ] OpenAPI at `/docs`
- [ ] Bind `127.0.0.1` only by default

### 2. Auth

- [ ] Single `API_TOKEN` from settings
- [ ] Dependency: header e.g. `Authorization: Bearer …` or `X-API-Token`
- [ ] Missing/wrong → 401; constant-time compare

### 3. Service layer

- [ ] `services/` for calendar, tasks, notes, files
- [ ] Routes call services only
- [ ] Reuse M2 concurrency + history behaviour

### 4. Workspace boundary

- [ ] User configures allowlisted roots (workspaces/folders)
- [ ] Every file read/write resolves real path and checks prefix
- [ ] Outside allowlist: deny; do not reveal existence of denied neighbours if you can avoid it (gap G7)
- [ ] Test: `files/workspace` allowed; `accountant`, `journal`, `workspace-old` denied

### 5. Concurrency + idempotency

- [ ] Updates require version/etag; stale → 409
- [ ] Idempotency-Key (or equivalent) on creates/writes so retries do not double-apply

### 6. Recurring events

- [ ] RRULE-style recurrence + per-instance exceptions
- [ ] Store TZ; expand correctly across DST
- [ ] Test with `calendar/events.json` + clock-change case

### 7. Limits

- [ ] Rate limit per token/local client
- [ ] Max request body size
- [ ] Document exceeded behaviour (429 / 413)

### 8. API versioning

- [ ] Prefix `/v1/...`
- [ ] Short written plan for deprecating `/v1` later (in plan or DEVIATIONS)

### 9. Event hooks

- [ ] Local callbacks/scripts notified on task/event changes (subprocess, webhook to localhost, or queue — pick one and justify)
- [ ] Failures in hooks must not corrupt core write

### 10. Request observability

- [ ] Middleware: run id, timestamp, duration, status into M1 observability

### 11. Tests + close

- [ ] `httpx` ASGI tests; no network
- [ ] Tag `m3-api`

## Seed probes

- `calendar/events.json`, `partner-calendar-export.ics`
- `phrases/time-phrases.json`
- `files/workspace` vs neighbours

## Acceptance

| Deliverable | Evidence |
|-------------|----------|
| Service layer | services + tests |
| Local HTTP API + docs | `/docs` |
| Safe errors | consistent handlers |
| Token auth | 401 tests |
| Access boundary | path tests |
| Stale update + idempotent write | 409 + replay tests |
| Recurrence + TZ | calendar tests |
| Rate/size limits | tests |
| API versions | `/v1` + plan |
| Event hooks | demo/script |
| Request observability | obs entries |
