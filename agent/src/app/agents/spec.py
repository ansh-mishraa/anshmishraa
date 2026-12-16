"""How a graph describes itself to the run manager."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from langgraph.graph import StateGraph

from app.agents.common import Deps


@dataclass(frozen=True)
class GraphSpec:
    kind: str
    description: str
    build: Callable[[Deps], StateGraph]  # uncompiled; the manager adds the checkpointer
    nodes: tuple[str, ...]  # in rough execution order (used for progress %)
    normalize_input: Callable[[dict[str, Any]], dict[str, Any]]  # validate; raise ValidationAppError
    to_result: Callable[[dict[str, Any]], dict[str, Any]]  # final state -> API result
    patchable: tuple[str, ...] = ()  # state keys a user may change when branching
    make_store: Callable[[Any], Any] = lambda session: None  # session -> persistence object
    # which part of the input decides "is this the same job?" (default: all of it)
    identity: Callable[[dict[str, Any]], Any] = lambda data: data
