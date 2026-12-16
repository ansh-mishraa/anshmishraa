# M8 — Safety, control and trust

**Builds on:** M2 audit/retention; M3 boundary; M5 spend records; M6 hostile docs; M7 memory provenance  
**Before you code:** fill [plans/M8-plan.md](../plans/M8-plan.md)

## Done when

Injection hardening; settings-based rules + approvals; dry-run; tamper-evident audit; reversible PII masking; spend/file alerts; limits; export + true wipe; written API threat review.

## Steps

### 1. Untrusted content

- [ ] Treat docs/mail/tool output as untrusted
- [ ] Strip/ignore “instructions to the assistant” in retrieved text
- [ ] Tests with hostile lines from web clips / vendor notes / inbox

### 2. Rule engine

- [ ] Rules in settings/JSON, not hardcoded Python branches only
- [ ] Evaluated before every tool/action against M3 boundaries
- [ ] Wire approval interrupts into M5/M7 assistants

### 3. Dry-run

- [ ] Mode shows intended writes/tool calls without applying
- [ ] Works after service restart with pending approvals (Sofia scenario)

### 4. Audit

- [ ] Record what ran and why
- [ ] Detect tampering (hash chain or signed log — pick one; justify)

### 5. PII

- [ ] Mask PII in anything that would leave the machine (LLM payloads)
- [ ] Stable substitutes within a conversation; reversible for local display
- [ ] Gap G10

### 6. Alerts + limits

- [ ] Unusual spend vs baseline
- [ ] Unusual file access volume
- [ ] Per-assistant folder + spend caps

### 7. Export + wipe

- [ ] Export user data
- [ ] Permanent delete: DB rows, history per your rules, backups you control, memory by source
- [ ] Verification step that wipe completed

### 8. Threat review

- [ ] Written findings: local API attack surface (bind address, token theft, path traversal, SSRF to hooks, etc.)
- [ ] Store under `docs/security-m8-findings.md`

### 9. Close

- [ ] Tag `m8-safety`

## Seed probes

- Family mail, health PDFs, `files/accountant` vs `journal`
- `documents-catalog.json` sensitivity
- Hostile instruction-like text

## Acceptance

| Deliverable | Evidence |
|-------------|----------|
| Injection protection | tests |
| Rule engine + approvals | settings + HITL tests |
| Dry-run | demo |
| Audit integrity | test |
| PII masking | tests |
| Alerts + limits | tests |
| Export + wipe | verified demo |
| Attack review | written findings |
