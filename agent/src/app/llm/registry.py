from __future__ import annotations

from dataclasses import asdict, dataclass

from app.errors import NotFoundError


@dataclass
class ModelSpec:
    provider: str
    model_id: str
    enabled: bool
    input_per_mtok: float  # USD per 1M input tokens
    output_per_mtok: float  # USD per 1M output tokens
    tier: int = 1  # rough capability tier; higher = stronger

    def to_dict(self) -> dict:
        return asdict(self)

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return round(
            input_tokens / 1_000_000 * self.input_per_mtok
            + output_tokens / 1_000_000 * self.output_per_mtok,
            8,
        )


DEFAULT_MODELS: list[ModelSpec] = [
    ModelSpec("anthropic", "claude-haiku-4-5", True, 1.0, 5.0, tier=1),
    ModelSpec("anthropic", "claude-sonnet-4-5", True, 3.0, 15.0, tier=2),
    ModelSpec("anthropic", "claude-opus-4-1", False, 15.0, 75.0, tier=3),
]


class ModelRegistry:
    def __init__(self, models: list[ModelSpec] | None = None) -> None:
        source = models if models is not None else DEFAULT_MODELS
        self._models: dict[str, ModelSpec] = {m.model_id: ModelSpec(**asdict(m)) for m in source}

    def list(self) -> list[ModelSpec]:
        return sorted(self._models.values(), key=lambda m: (m.provider, m.tier, m.model_id))

    def get(self, model_id: str) -> ModelSpec:
        spec = self._models.get(model_id)
        if spec is None:
            raise NotFoundError(f"Unknown model: {model_id}")
        return spec

    def has(self, model_id: str) -> bool:
        return model_id in self._models

    def set_enabled(self, model_id: str, enabled: bool) -> None:
        self.get(model_id).enabled = enabled


_registry: ModelRegistry | None = None


def get_registry() -> ModelRegistry:
    global _registry
    if _registry is None:
        _registry = ModelRegistry()
    return _registry


def reset_registry(registry: ModelRegistry | None = None) -> None:
    global _registry
    _registry = registry
