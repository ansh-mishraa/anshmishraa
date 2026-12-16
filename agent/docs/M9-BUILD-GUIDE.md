# M9 — Multi-agent and workflow creator

**Builds on:** M2 history; M3 hooks/boundaries; M4 queue/missed rules; M5 routing/budgets; M6/M7 retrieval/memory/runs; M8 rules/dry-run/approvals  
**Before you code:** fill [plans/M9-plan.md](../plans/M9-plan.md)

## Done when

Single router entry; user assistants + sandboxed plugins; MCP under safety rules; versioned workflow language; validate/simulate; HITL; compensation; multi-trigger; run records.

## Steps

### 1. Entry router

- [ ] One endpoint/chat entry picks assistant(s) or admits none
- [ ] Learn from user corrections (store feedback; bias future routing)
- [ ] Use `feedback-samples.json` patterns

### 2. User-defined assistants + plugins

- [ ] Declarative assistant defs
- [ ] Plugins run only in restricted folder under M8 rules

### 3. MCP

- [ ] Attach external MCP tool servers
- [ ] Every call passes M8 rule engine + boundary

### 4. Workflow language

- [ ] Loops, conditions, variables, sub-workflows
- [ ] Store + inspect; versions via M2 change history
- [ ] Plain-language → workflow (best-effort) with user edit

### 5. Validate + simulate

- [ ] Static checks before first real run
- [ ] Simulate using M8 dry-run

### 6. HITL + compensation

- [ ] Approval steps with timeout + escalation
- [ ] On later failure, undo earlier reversible steps (policy documented)

### 7. Triggers

- [ ] Schedule (M4)
- [ ] File change, inbox item, calendar event, workflow finished (M3 hooks)

### 8. Records

- [ ] What each workflow run did; link obs run ids

### 9. Close

- [ ] Tag `m9-workflows`

## Seed probes

- `conversations/c01-weekly-routine.json`, `c02-routine-update.json`
- `inbox/`, `documents/incoming/`
- Mixed requests needing 0/1/2 assistants

## Acceptance

| Deliverable | Evidence |
|-------------|----------|
| Router + corrections | tests |
| User assistants + plugins | sandbox tests |
| MCP + safety | gated calls |
| Workflow language + versions | history tests |
| Validate + simulate | dry-run |
| HITL + undo | tests |
| Triggers | demos |
| Run records | obs/DB |
