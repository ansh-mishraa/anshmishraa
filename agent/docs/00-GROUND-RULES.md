# Ground rules

- Local first. Data, state, and processing stay on the machine.
- Only LLM provider traffic leaves (Anthropic). No usage tracking services, no hosted DB.
- PostgreSQL + pgvector via local Docker (see `DEVIATIONS.md`). No Redis, Celery, Kubernetes, or RBAC.
- One local API token. No user accounts or roles.
- Bring your own keys: `ANTHROPIC_API_KEY`, DB password, `API_TOKEN` in `.env` only.
- Never commit secrets, tokens, or personal data.
- Milestones stack. Earlier behaviour must keep working.
- Tests are part of every deliverable. No live LLM unless the milestone says so.
