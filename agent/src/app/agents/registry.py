from __future__ import annotations

from app.agents.spec import GraphSpec
from app.errors import ValidationAppError


def _specs() -> dict[str, GraphSpec]:
    from app.agents import email, meetings, presentations

    return {s.kind: s for s in (meetings.SPEC, presentations.SPEC, email.SPEC)}


def get_spec(kind: str) -> GraphSpec:
    specs = _specs()
    if kind not in specs:
        raise ValidationAppError(f"Unknown run kind '{kind}'. Choose from: {sorted(specs)}")
    return specs[kind]


def list_specs() -> list[GraphSpec]:
    return list(_specs().values())
