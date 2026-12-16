# M7 — LangGraph assistants and long-term memory

**Builds on:** M2 history/search; M3 task services; M4 jobs/progress; M5 context; M6 graph/contradictions  
**Before you code:** fill [plans/M7-plan.md](../plans/M7-plan.md)

All LLM calls still go through the M5 gateway (Anthropic).

## Done when

Meeting analyzer, HTML presentation creator, email draft assistant; durable multi-step runs (resume/replay/branch/compare); parallel + self-check; long-term memory with provenance; progress feed; failure handling.

## Steps

### 1. Graph runtime

- [ ] LangGraph state, nodes, conditional edges
- [ ] Checkpointer in Postgres (or LangGraph store backed by PG)
- [ ] Thread ids survive restart

### 2. Meeting notes analyzer

- [ ] Transcript → summary, decisions, commitments
- [ ] Speaker attribution
- [ ] Trends across `meeting-transcripts/` series
- [ ] Follow-ups created via task service (idempotent — no dupes on re-run)

### 3. Presentation creator

- [ ] Topic/doc → **single self-contained HTML** file
- [ ] Layered templates; brand rules from `seed-data/brand/`
- [ ] Charts or images included
- [ ] Interrupt mid-run → resume

### 4. Email assistant

- [ ] Helps draft replies from `mail/threads/`
- [ ] Does not send or act externally

### 5. Run control

- [ ] Examine state; resume; replay; branch
- [ ] Side-by-side compare of replays
- [ ] Parallel steps; define partial-failure policy
- [ ] Self-critique/revise loop with hard iteration cap

### 6. Long-term memory

- [ ] Cross-conversation facts; user-可控 CRUD
- [ ] Merge duplicates; drop stale; resolve conflicts (use M6 contradiction ideas)
- [ ] Every fact: source + confidence; answer “why do you believe this?”

### 7. Progress + failures

- [ ] Stream run progress on M4 feed
- [ ] Temporary vs permanent failure paths; retries via graph/jobs

### 8. Tests + close

- [ ] Fake LLM nodes in tests
- [ ] Idempotent task creation test
- [ ] Tag `m7-assistants-memory`

## Seed probes

- `meeting-transcripts/mt01`–`mt07`
- `mail/threads/*`, `brand/*`
- Conversations with contradicting facts

## Acceptance

| Deliverable | Evidence |
|-------------|----------|
| Meeting analyzer | demo + idempotent tasks |
| HTML presentation | artifact opens offline |
| Email prepare-only | no send side effects |
| Resume/replay/branch/compare | tests |
| Parallel + self-check | tests |
| Memory + why | API/tests |
| Progress + failures | feed + tests |
