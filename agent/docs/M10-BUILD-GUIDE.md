# M10 — Monitoring, evaluation, shipping

**Builds on:** M1–M4 obs; M5 usage/prompts; M6 quality; M7/M9 runs; M8 findings  
**Before you code:** fill [plans/M10-plan.md](../plans/M10-plan.md)

## Done when

Run lookup; LLM-as-judge evals (≥5 categories) with statistical gates; synthetic cases; cost forecast; local crash reports; fault injection + recovery; dep audit; consolidated security report; packaged CLI; CI; stranger docs; optional container.

## Steps

### 1. Run explorer

- [ ] Lookup by run id: assistants, timing, cost
- [ ] Honour privacy/redaction rules from M1/M8

### 2. Evaluation

- [ ] Dataset / expected flows spanning ≥5 request categories
- [ ] LLM judge via gateway (Anthropic); optional variance study as stretch
- [ ] Compare against `feedback-samples.json` human labels where useful

### 3. Regression gates

- [ ] Block changes that worsen metrics with sound stats (not single-run flukes)
- [ ] Include prompt-version compares from M5

### 4. Synthetic cases

- [ ] Generator for new assistant test cases from seed-like shapes

### 5. Cost report

- [ ] Usage/cost report; forecast; what-if budgets

### 6. Crash reporting

- [ ] Local-only by default; explicit opt-in to leave the machine

### 7. Fault injection

- [ ] Kill mid-save
- [ ] Damaged files
- [ ] Slow/failing LLM (fake)
- [ ] Document recovery targets; demonstrate them

### 8. Security pack

- [ ] Dependency vulnerability check
- [ ] Consolidate with M8 findings → final report

### 9. Package + ops

- [ ] Installable package + CLI for start/migrate/jobs/status/export
- [ ] Health check includes Postgres
- [ ] Optional Dockerfile for the API service (DB already compose)

### 10. CI + docs

- [ ] Lint/test on PR without you present (GitHub Actions or similar)
- [ ] Docs for someone who never saw the code (expand README)
- [ ] Prove egress: only Anthropic (document how to verify)

### 11. Close

- [ ] Tag `m10-shipping`
- [ ] Fill `PROGRESS.md` final row

## Seed probes

- Whole seed world as restore/compare fixture
- Older CSV / ICS imports
- `feedback-samples.json`

## Acceptance

| Deliverable | Evidence |
|-------------|----------|
| Run lookup | CLI/API |
| Judge + 5 categories | eval report |
| Statistical gates | CI/job |
| Synthetic cases | generator |
| Cost forecast | report |
| Local crash reports | config |
| Fault injection | demos |
| Dep + security report | files |
| Packaged CLI | install from clean env |
| CI + docs | green workflow + README |
