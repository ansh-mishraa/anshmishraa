# M5 — LLM gateway and first agents

**Builds on:** M1 settings; M2 conversations; M3 services; M4 limiter/jobs/progress  
**Before you code:** fill [plans/M5-plan.md](../plans/M5-plan.md)

Primary provider: **Anthropic**. Key: `ANTHROPIC_API_KEY` in `.env` only.

## Done when

One gateway; model registry + prices; default model checks; configurable fallback; exhausted error; usage/cost ledger; four assistants via services; offline tests for fallback/cost/key safety.

## Steps

### 1. Gateway module

- [ ] `app/llm/gateway.py` — every model call enters here
- [ ] LangChain Anthropic chat model behind the gateway
- [ ] Read key from env only; never persist to DB; never log; never return from API

### 2. Model registry

- [ ] Config list: provider, model id, enabled, input/output price
- [ ] API or CLI: list providers/models + prices
- [ ] Defaults: `DEFAULT_MODEL`, `FALLBACK_MODEL` from settings (see `.env.example`)

### 3. Default model changes

- [ ] Changing default checks availability/enabled
- [ ] Block if unavailable/disabled
- [ ] Warn if new model is much stronger/more expensive
- [ ] Cover in unit tests with fakes

### 4. Retry + fallback

- [ ] Settings: max retries, wait, which errors trigger fallback, fallback order
- [ ] Not hardcoded only in source — user-tunable
- [ ] Distinct error when all options exhausted (what was tried)

### 5. Usage ledger

- [ ] Store input/output (redacted), tokens, cost, success/fail, fallbacks, model id
- [ ] Total cost query
- [ ] Tie rows to observability run id

### 6. Assistants

- [ ] General chatbot
- [ ] Personalised assistant (profile/preferences from seed)
- [ ] Calendar assistant → calendar service only
- [ ] Task assistant → task service only
- [ ] Tools go through M3 services (boundary + concurrency)

### 7. Short-term memory

- [ ] Conversation persistence from M2
- [ ] Truncate/summarise context without dropping early commitments (Diego scenario)

### 8. Offline tests (mandatory)

Fake the provider (no network):

- [ ] Retry then fallback
- [ ] Exhausted fallback error
- [ ] Default model change block + warning
- [ ] Cost calculation + total
- [ ] Key never in logs or HTTP responses (assert on captured logs)

### 9. Manual smoke (optional, not for CI)

- [ ] Real Anthropic call once with your key
- [ ] Confirm cost row written

### 10. Close

- [ ] Tag `m5-llm-gateway`

## Seed probes

- `conversations/` short + long
- `profile/personas.json`, `vocabulary.json`
- `feedback-samples.json` for later eval hints

## Acceptance

| Deliverable | Evidence |
|-------------|----------|
| Single gateway | code path |
| Keys env-only | tests |
| Models + prices | list endpoint/CLI |
| Default change checks | tests |
| Fallback settings | tests |
| Exhausted error | test |
| Usage + cost total | tests |
| Four assistants | demos/tests with fakes |
| No live LLM in CI | pytest |
