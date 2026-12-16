# Code style

- Names over comments. Almost no `#` narrative comments.
- Docstrings only for public API contracts assessors will call.
- No commented-out code.
- Type hints on public functions.
- Secrets: `SecretStr` / env only; never log or return them.
- Services own business rules; routes stay thin.
- Prefer `async`/`await` and `Promise`-style parallel gathers (`asyncio.gather`) where I/O waits.
- One clear error type hierarchy for API mapping.
