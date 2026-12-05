"""Text embeddings for the Company Brain (Slice 6a): memories now, knowledge chunks in Slice 6b.

* ``fake``   — deterministic signed feature hashing (word unigrams + character trigrams, blake2b — never Python's
  salted ``hash()``), L2-normalised. Similar wording lands close together, so retrieval is testable offline.
* ``openai`` — ``OPENAI_EMBEDDING_MODEL`` (default ``text-embedding-3-small``, 1536 dims).

Both return ``EMBEDDING_DIM`` floats so the pgvector column never changes size when you switch providers; a
row's ``embedding_model`` says which one wrote it.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
from typing import Protocol

from backend.config import Settings, get_settings
from backend.models import EMBEDDING_DIM

log = logging.getLogger("finance.brain")
_WORD = re.compile(r"[a-z0-9]+")


class EmbeddingError(RuntimeError):
    pass


class Embedder(Protocol):
    model: str

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


def _features(text: str) -> list[str]:
    low = text.lower()
    words = _WORD.findall(low)
    feats = [f"w:{w}" for w in words]
    for w in words:
        padded = f"#{w}#"
        feats.extend(f"c:{padded[i:i + 3]}" for i in range(len(padded) - 2))
    return feats


def fake_vector(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    vec = [0.0] * dim
    for feat in _features(text):
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        n = int.from_bytes(digest, "big")
        weight = 2.0 if feat.startswith("w:") else 1.0
        vec[n % dim] += weight if (n >> 63) & 1 else -weight
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec] if norm else vec


class FakeEmbedder:
    model = "fake-hash-v1"

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [fake_vector(t) for t in texts]


class OpenAIEmbedder:
    def __init__(self, settings: Settings) -> None:
        if not settings.openai_api_key:
            raise EmbeddingError("EMBEDDING_PROVIDER=openai but OPENAI_API_KEY is empty (set it in backend/.env).")
        self.settings = settings
        self.model = settings.openai_embedding_model

    async def embed(self, texts: list[str]) -> list[list[float]]:
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=self.settings.openai_api_key)
        res = await client.embeddings.create(model=self.model, input=texts, dimensions=EMBEDDING_DIM)
        return [list(item.embedding) for item in sorted(res.data, key=lambda d: d.index)]


def get_embedder(settings: Settings | None = None) -> Embedder:
    s = settings or get_settings()
    provider = (s.embedding_provider or "openai").strip().lower()
    if provider == "openai":
        return OpenAIEmbedder(s)
    if provider == "fake":
        return FakeEmbedder()
    raise EmbeddingError(f"Unknown EMBEDDING_PROVIDER '{s.embedding_provider}' (use 'fake' or 'openai').")


async def embed_one(text: str, embedder: Embedder | None = None) -> tuple[list[float] | None, str | None]:
    """Best effort: a memory is still saved (and found by subject) if the embedding call fails."""
    emb = embedder or get_embedder()
    try:
        return (await emb.embed([text]))[0], emb.model
    except Exception:
        if isinstance(emb, FakeEmbedder):
            raise
        log.warning("Embedding failed; saved the memory without a vector", exc_info=True)
        return None, None
