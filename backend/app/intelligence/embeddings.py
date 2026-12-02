"""Text embeddings for semantic search over entities.

Uses Gemini embeddings when GEMINI_API_KEY is configured, otherwise a deterministic local
feature-hashing embedder so semantic search still works offline. Each provider writes to its own
Qdrant collection, so vectors from different models are never mixed.
"""
import hashlib
import logging
import math
import re
from typing import List, Optional

from ..core.config import settings

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[A-Za-z][a-z]+|[A-Z]+(?![a-z])|\d+")


class Embedder:
    name: str = "base"

    async def embed(self, texts: List[str]) -> List[List[float]]:
        raise NotImplementedError


class HashingEmbedder(Embedder):
    """Bag of identifier sub-tokens and bigrams hashed into a fixed-size, L2-normalized vector."""

    def __init__(self, dim: int = 384):
        self.dim = dim
        self.name = f"local-hash-{dim}"

    @staticmethod
    def tokens(text: str) -> List[str]:
        toks = [t.lower() for t in _TOKEN_RE.findall(text)]
        return toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:])]

    def _vector(self, text: str) -> List[float]:
        vec = [0.0] * self.dim
        for tok in self.tokens(text):
            h = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "big")
            vec[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    async def embed(self, texts: List[str]) -> List[List[float]]:
        return [self._vector(t) for t in texts]


class GeminiEmbedder(Embedder):
    def __init__(self, model: str, api_key: str):
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        self._client = GoogleGenerativeAIEmbeddings(model=model, google_api_key=api_key)
        self.name = "gemini-" + re.sub(r"[^a-z0-9]+", "-", model.lower().split("/")[-1]).strip("-")

    async def embed(self, texts: List[str]) -> List[List[float]]:
        out: List[List[float]] = []
        for i in range(0, len(texts), 100):
            out.extend(await self._client.aembed_documents(texts[i:i + 100]))
        return out


_override: Optional[Embedder] = None


def set_embedder_override(embedder: Optional[Embedder]) -> None:
    """Test hook."""
    global _override
    _override = embedder


def get_embedder(provider: Optional[str] = None) -> Embedder:
    """The configured embedder, or the one named `provider` (to query an existing index)."""
    if _override is not None:
        return _override
    local = HashingEmbedder()
    if provider == local.name:
        return local
    if settings.GEMINI_API_KEY:
        try:
            return GeminiEmbedder(settings.GEMINI_EMBEDDING_MODEL, settings.GEMINI_API_KEY)
        except Exception as e:
            logger.warning(f"Gemini embeddings unavailable, using local embedder: {e}")
    return local
