"""Embedding backends. Embeddings are local (no network) except a one-time model download."""

from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol

from app.db.models.knowledge import EMBED_DIM
from app.errors import SettingsError
from app.settings import get_settings

_TOKEN = re.compile(r"[a-z0-9]+")


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashEmbedder:
    """Deterministic feature-hashing embedder (unigrams + bigrams). Offline; used in tests/dev.

    Not semantically smart (it is lexical), but stable and good enough to exercise the pipeline.
    """

    name = "hash-384"
    dim = EMBED_DIM

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        tokens = _TOKEN.findall(text.lower())
        feats = tokens + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:])]
        for f in feats:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
            idx = h % self.dim
            vec[idx] += 1.0 if (h >> 63) & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]


class FastEmbedEmbedder:
    """Real local embeddings via fastembed (ONNX). Downloads the model once, then runs offline."""

    dim = EMBED_DIM

    def __init__(self, model: str) -> None:
        self.name = model
        self._model = None

    def _load(self):
        if self._model is None:
            from fastembed import TextEmbedding

            self._model = TextEmbedding(model_name=self.name)
        return self._model

    def embed(self, texts: list[str]) -> list[list[float]]:
        model = self._load()
        vectors = [[float(x) for x in v] for v in model.embed(texts)]
        if vectors and len(vectors[0]) != self.dim:
            raise SettingsError(
                f"Embedding model {self.name} outputs {len(vectors[0])} dims; the index needs {self.dim}. "
                "Pick a 384-d model or migrate the vector column."
            )
        return vectors


_embedder: Embedder | None = None


def get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        s = get_settings()
        if s.embedding_backend == "hash":
            _embedder = HashEmbedder()
        else:
            _embedder = FastEmbedEmbedder(s.embedding_model)
    return _embedder


def set_embedder(embedder: Embedder | None) -> None:
    global _embedder
    _embedder = embedder


def to_pg_vector(vec: list[float]) -> str:
    """pgvector text literal, e.g. '[0.1,0.2]' (cast server-side; no driver codec needed)."""
    return "[" + ",".join(f"{x:.7g}" for x in vec) + "]"
