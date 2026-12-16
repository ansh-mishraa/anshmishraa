# M4 — Concurrent work, streaming, background jobs

**Builds on:** M1 hot settings; M2 storage for queue; M3 idempotency, recurrence/TZ, hooks, boundary  
**Before you code:** fill [plans/M4-plan.md](../plans/M4-plan.md)

## Done when

Responsive API under load; streaming + cancel; durable Postgres jobs with priority/backoff/dead handling; work limiter; missed-job policies; schedules; resumable uploads; progress feed; cache; job observability.

## Steps

### 1. Keep API responsive

- [ ] No blocking CPU on the event loop for heavy work
- [ ] Offload to thread/process or job row as needed

### 2. Streaming

- [ ] Endpoint streams tokens/chunks (SSE or WebSocket — pick one)
- [ ] Client disconnect / cancel stops work

### 3. Job queue (Postgres)

- [ ] Tables: jobs, attempts, status, priority, run_after, payload
- [ ] Worker process claims with `FOR UPDATE SKIP LOCKED`
- [ ] Exponential backoff on failure; terminal dead-letter behaviour defined
- [ ] Survives API restart

### 4. Work limiter

- [ ] Cap concurrent jobs so interactive requests stay fast
- [ ] Setting hot-reloadable if marked safe in M1

### 5. Missed work while off

- [ ] Per job kind: run late | drop | merge (gap G8)
- [ ] Tests for each policy

### 6. Schedules

- [ ] One-off + repeating jobs
- [ ] Reminders + daily briefing kinds
- [ ] History kept; TZ/recurrence rules from M3

### 7. Uploads + imports

- [ ] Chunked/resumable upload
- [ ] Content-type / safety checks
- [ ] Long import as cancelable job
- [ ] Boundary enforced on target paths

### 8. Progress feed

- [ ] Single live channel for many job/request ids
- [ ] Demo: one client sees upload + job + stream status

### 9. Cache

- [ ] Cache expensive read results where safe
- [ ] Invalidate on write; never serve proven-stale user data

### 10. Observability + close

- [ ] Job start/wait/retry/complete/fail → M1 obs
- [ ] Tag `m4-jobs`

## Seed probes

- `documents/misc/` awkward files
- `inbox/` arrivals
- Phrases + March 2026 reference for missed weekend jobs

## Acceptance

| Deliverable | Evidence |
|-------------|----------|
| Responsive under slow work | test/demo |
| Stream + cancel | test |
| Durable queue + backoff + dead | worker tests |
| Work limiter | test |
| Missed-job rules | gap + tests |
| Schedules | reminder/briefing tests |
| Resumable upload + cancel import | tests |
| Progress feed | demo |
| Cache correctness | tests |
| Job observability | obs records |
