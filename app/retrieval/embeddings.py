"""Embedding client implementations and safe factory for VERA B04."""

from __future__ import annotations

import hashlib
import math
import re
from typing import List, Optional, Sequence, Tuple

from app.config import Settings
from app.retrieval.contracts import EmbeddingBatchResult, EmbeddingClient

DEFAULT_EMBEDDING_DIMENSIONS = 384
_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_+./-]*")


class EmbeddingProviderError(RuntimeError):
    """Raised when an embedding provider is misconfigured or fails closed."""


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    if len(vec_a) != len(vec_b) or not vec_a:
        raise ValueError("Vectors must be non-empty and equal length.")
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return float(dot / (norm_a * norm_b))


def _l2_normalize(raw: List[float]) -> Tuple[float, ...]:
    norm = math.sqrt(sum(v * v for v in raw))
    if norm <= 0.0:
        out = [0.0] * len(raw)
        if out:
            out[0] = 1.0
        return tuple(out)
    return tuple(round(v / norm, 8) for v in raw)


class DeterministicFakeEmbeddingClient:
    """Zero-network deterministic embedding client projecting normalized tokens into unit vectors.

    Produces repeatable cosine similarity signals for overlapping terms, aliases, and phrases
    so offline unit, security, Recall@6, and latency tests require no paid external APIs.
    """

    def __init__(
        self,
        *,
        dimensions: int = DEFAULT_EMBEDDING_DIMENSIONS,
        model_name: str = "fake-b04-384",
    ) -> None:
        if dimensions < 8:
            raise ValueError("dimensions must be >= 8.")
        self.dimensions = int(dimensions)
        self.model_name = model_name

    def _embed_one(self, text: str) -> Tuple[Tuple[float, ...], int]:
        clean = (text or "").strip()
        if not clean:
            raise ValueError("Embedding text must be non-empty.")
        tokens = _TOKEN_RE.findall(clean.lower())
        if not tokens:
            tokens = [clean.lower()]
        vec = [0.0] * self.dimensions
        # Unigrams + bigrams with signed feature hashing preserve phrase and term overlap.
        features: List[Tuple[str, float]] = [(tok, 1.0) for tok in tokens]
        for i in range(len(tokens) - 1):
            features.append((f"{tokens[i]}_{tokens[i + 1]}", 1.35))

        for feat, weight in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign * weight
        return _l2_normalize(vec), max(1, len(tokens))

    def embed_texts(self, texts: Sequence[str]) -> EmbeddingBatchResult:
        if not texts:
            raise ValueError("texts must not be empty.")
        vectors: List[Tuple[float, ...]] = []
        total_tokens = 0
        for item in texts:
            vec, tok_cnt = self._embed_one(item)
            vectors.append(vec)
            total_tokens += tok_cnt
        return EmbeddingBatchResult(
            vectors=tuple(vectors),
            model_name=self.model_name,
            dimensions=self.dimensions,
            total_tokens=total_tokens,
            estimated_cost_usd=0.0,
        )

    def embed_query(self, query_text: str) -> Tuple[float, ...]:
        return self.embed_texts([query_text]).vectors[0]


class OpenAIEmbeddingClient:
    """Configurable OpenAI embedding client wrapped behind `EmbeddingClient`."""

    # Approximate list rate ($0.02 / 1M tokens for text-embedding-3-small) for telemetry only.
    _USD_PER_MILLION_TOKENS = 0.02

    def __init__(
        self,
        *,
        api_key: str,
        model_name: str = "text-embedding-3-small",
        dimensions: int = DEFAULT_EMBEDDING_DIMENSIONS,
        timeout: int = 30,
    ) -> None:
        if not (api_key or "").strip():
            raise EmbeddingProviderError("OPENAI_API_KEY is required when embedding_provider='openai'.")
        self.api_key = api_key.strip()
        self.model_name = model_name
        self.dimensions = int(dimensions)
        self.timeout = int(timeout)

    def embed_texts(self, texts: Sequence[str]) -> EmbeddingBatchResult:
        if not texts:
            raise ValueError("texts must not be empty.")
        cleaned = [(t or "").strip() for t in texts]
        if any(not t for t in cleaned):
            raise ValueError("All embedding texts must be non-empty.")
        try:
            import openai

            client = openai.OpenAI(api_key=self.api_key, timeout=self.timeout)
            resp = client.embeddings.create(
                model=self.model_name,
                input=cleaned,
                dimensions=self.dimensions,
            )
            vectors = tuple(_l2_normalize([float(x) for x in item.embedding]) for item in resp.data)
            if len(vectors) != len(cleaned):
                raise EmbeddingProviderError("Embedding response count mismatch.")
            if any(len(v) != self.dimensions for v in vectors):
                raise EmbeddingProviderError("Embedding response dimension mismatch.")
            usage = getattr(resp, "usage", None)
            total_tokens = int(getattr(usage, "total_tokens", 0) or sum(len(t.split()) for t in cleaned))
        except EmbeddingProviderError:
            raise
        except Exception as exc:
            raise EmbeddingProviderError(f"OpenAI embedding request failed: {type(exc).__name__}") from exc

        cost = (total_tokens / 1_000_000.0) * self._USD_PER_MILLION_TOKENS
        return EmbeddingBatchResult(
            vectors=vectors,
            model_name=self.model_name,
            dimensions=self.dimensions,
            total_tokens=total_tokens,
            estimated_cost_usd=round(cost, 8),
        )

    def embed_query(self, query_text: str) -> Tuple[float, ...]:
        return self.embed_texts([query_text]).vectors[0]


def get_embedding_client(settings: Optional[Settings] = None) -> EmbeddingClient:
    """Instantiate the configured embedding client without silently falling back on misconfiguration."""
    eff = settings or Settings()
    provider = (eff.embedding_provider or "fake").strip().lower()
    if provider == "fake":
        return DeterministicFakeEmbeddingClient(
            dimensions=eff.embedding_dimensions,
            model_name=eff.embedding_model or "fake-b04-384",
        )
    if provider == "openai":
        return OpenAIEmbeddingClient(
            api_key=eff.openai_api_key,
            model_name=eff.embedding_model or "text-embedding-3-small",
            dimensions=eff.embedding_dimensions,
            timeout=eff.request_timeout,
        )
    raise EmbeddingProviderError(f"Unsupported embedding provider: {provider!r}")
