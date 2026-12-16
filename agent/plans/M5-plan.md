# M5 plan — LLM gateway and first agents

## Risks

- Provider SDK errors leak the API key in messages → gateway normalises every failure to `ProviderError(kind)` and never forwards the SDK message.
- Fallback silently doubles cost → ledger records `requested_model`, `model_id`, `fallbacks`, `attempts` per call.
- Assistants write bad data through tools → tools only call M3 services (validation, versioning, hooks); unknown tools are refused.

## Assumptions

- Anthropic is primary; key only from env (`ANTHROPIC_API_KEY`), never stored in DB, logs, ledger or responses.
- Prices are USD per 1M tokens in `llm/registry.py` (user-overridable later); unknown model ids are blocked.
- Tool use is a single `ACTION {json}` line (one tool per turn) — simple, testable with fakes, no provider function-calling dependency.

## Gaps in the brief

| Gap | Choice |
|-----|--------|
| Which errors trigger fallback | `llm_fallback_on` setting (default rate_limit, timeout, overloaded, server_error, unavailable). Auth / bad_request fail fast. |
| Retry vs fallback order | `llm_max_retries` on the same model, then next model in `llm_fallback_order` (default: `FALLBACK_MODEL`) |
| "Much stronger/more expensive" | Warn at ≥2x combined price or higher tier; block only unknown/disabled |
| Ledger text | Stored **redacted** (secrets, key-shaped strings, emails, card-like numbers) |
| Context truncation | Pin commitment-like messages + system, fill rest with recent turns, note omitted count (`llm/context.py`) |

## Done when

- [x] Single gateway; keys never in DB/logs/responses
- [x] List models + prices; default model change checks/warnings
- [x] Configurable retry/fallback; exhausted error
- [x] Usage + cost ledger + totals
- [x] Chatbot, personalised, calendar, task assistants via services
- [x] Offline tests: fallback, exhausted, model change, cost, no key leak
- [ ] Optional: one real Anthropic smoke call (manual)
- [ ] Alembic migration for `llm_usage` applied (needs Docker)
- [ ] Tag `m5-llm-gateway`
