"""Manual live check: one tiny real Anthropic call through the gateway.

    uv run python -m app.llm.smoke            # no DB needed (in-memory ledger)
    uv run python -m app.llm.smoke --db       # also writes the row to llm_usage

Costs a fraction of a cent. Never prints the key.
"""

from __future__ import annotations

import argparse
import asyncio

from app.llm.gateway import LLMGateway
from app.llm.ledger import DbLedger, InMemoryLedger
from app.llm.types import ChatMessage
from app.logging_config import configure_logging
from app.observability import start_run
from app.settings import get_settings


async def _run(use_db: bool, model: str | None) -> None:
    settings = get_settings()
    settings.require_anthropic_api_key()  # clear error if .env is missing it
    configure_logging(settings)
    start_run(settings)

    messages = [
        ChatMessage("system", "Reply in at most 8 words."),
        ChatMessage("user", "Say hello and name the model family you are."),
    ]

    if use_db:
        from app.db.session import session_scope

        async with session_scope() as session:
            ledger = DbLedger(session)
            result = await LLMGateway(ledger=ledger).complete(messages, model=model, purpose="smoke")
            total = await ledger.total_cost()
    else:
        ledger = InMemoryLedger()
        result = await LLMGateway(ledger=ledger).complete(messages, model=model, purpose="smoke")
        total = await ledger.total_cost()

    print(f"model:     {result.model_id}")
    print(f"reply:     {result.text.strip()}")
    print(f"tokens:    {result.input_tokens} in / {result.output_tokens} out")
    print(f"cost:      ${result.cost_usd:.6f}")
    print(f"fallbacks: {result.fallbacks_used or 'none'} (attempts={result.attempts})")
    print(f"ledger total: ${total:.6f} ({'llm_usage table' if use_db else 'in-memory'})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Live Anthropic smoke test via the gateway")
    parser.add_argument("--db", action="store_true", help="record to the llm_usage table")
    parser.add_argument("--model", default=None, help="override model id (default: DEFAULT_MODEL)")
    args = parser.parse_args()
    asyncio.run(_run(args.db, args.model))


if __name__ == "__main__":
    main()
