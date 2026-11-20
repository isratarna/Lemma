"""Embedders: Voyage AI (Anthropic's recommended embeddings partner) and a local fallback.

``LocalEmbedder`` needs no network: signed feature hashing of unigrams and bigrams with
sublinear term frequency, L2-normalised. It captures lexical overlap only (no synonyms), which
is enough for offline dev and tests; hybrid search also runs BM25 alongside it.
"""

import itertools
import math
import time
from collections import Counter

import httpx2 as httpx

from app.ai.base import EmbedResult, InputType, Usage
from app.ai.pricing import voyage_cost
from app.ai.text import content_tokens, stable_hash

VOYAGE_URL = "https://api.voyageai.com/v1/embeddings"
VOYAGE_BATCH = 128


class LocalEmbedder:
    provider = "local"
    similarity_floor = 0.2

    def __init__(self, dim: int = 512) -> None:
        self.dim = dim
        self.name = f"local-hash-{dim}"

    def _vector(self, text: str) -> list[float]:
        tokens = content_tokens(text)
        feats = Counter(tokens)
        feats.update(f"{a} {b}" for a, b in itertools.pairwise(tokens))
        vec = [0.0] * self.dim
        for feat, count in feats.items():
            h = stable_hash(feat)
            sign = 1.0 if (h >> 63) & 1 else -1.0
            weight = (1.0 + math.log(count)) * (0.5 if " " in feat else 1.0)
            vec[h % self.dim] += sign * weight
        norm = math.sqrt(sum(v * v for v in vec))
        return [v / norm for v in vec] if norm else vec

    def embed(self, texts: list[str], *, input_type: InputType) -> EmbedResult:
        started = time.perf_counter()
        vectors = [self._vector(t) for t in texts]
        usage = Usage(
            model=self.name,
            provider=self.provider,
            input_tokens=sum(len(t) // 4 for t in texts),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        return EmbedResult(vectors=vectors, usage=usage)


class VoyageEmbedder:
    """Voyage AI embeddings over its REST API (no extra SDK dependency)."""

    provider = "voyage"
    # Dense models give unrelated text a baseline similarity; tune on real data.
    similarity_floor = 0.3

    def __init__(
        self,
        api_key: str,
        model: str = "voyage-3.5",
        dim: int = 1024,
        timeout: float = 60.0,
        max_retries: int = 4,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.dim = dim
        self.name = f"voyage:{model}:{dim}"
        self.max_retries = max_retries
        self._client = httpx.Client(timeout=timeout)

    def _post(self, batch: list[str], input_type: InputType) -> dict:
        body = {
            "input": batch,
            "model": self.model,
            "input_type": input_type,
            "output_dimension": self.dim,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        delay = 1.0
        for attempt in range(self.max_retries + 1):
            try:
                res = self._client.post(VOYAGE_URL, json=body, headers=headers)
            except httpx.TransportError:
                if attempt == self.max_retries:
                    raise
            else:
                if res.status_code == 429 or res.status_code >= 500:
                    if attempt == self.max_retries:
                        res.raise_for_status()
                else:
                    res.raise_for_status()
                    return res.json()
            time.sleep(delay)
            delay = min(delay * 2, 30.0)
        raise RuntimeError("unreachable")

    def embed(self, texts: list[str], *, input_type: InputType) -> EmbedResult:
        started = time.perf_counter()
        vectors: list[list[float]] = []
        tokens = 0
        for i in range(0, len(texts), VOYAGE_BATCH):
            batch = [t or " " for t in texts[i : i + VOYAGE_BATCH]]
            data = self._post(batch, input_type)
            rows = sorted(data["data"], key=lambda r: r["index"])
            vectors.extend(r["embedding"] for r in rows)
            tokens += int(data.get("usage", {}).get("total_tokens", 0))
        usage = Usage(
            model=self.model,
            provider=self.provider,
            input_tokens=tokens,
            cost_usd=voyage_cost(self.model, tokens),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        return EmbedResult(vectors=vectors, usage=usage)
