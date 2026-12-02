"""Qdrant vector index of semantic entities, one collection per embedding provider."""
import logging
import re
import uuid
from typing import Any, Dict, List, Optional

from qdrant_client import AsyncQdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    FilterSelector,
    MatchValue,
    PayloadSchemaType,
    PointStruct,
    VectorParams,
)

from ..core.config import settings

logger = logging.getLogger(__name__)

_POINT_NAMESPACE = uuid.UUID("5d8f9a52-6f4e-4f8e-9a4c-ae0150000000")


def collection_for(provider: str) -> str:
    return "aegis_entities_" + re.sub(r"[^a-z0-9]+", "_", provider.lower()).strip("_")


def point_id(repo_id: int, entity_id: str) -> str:
    return str(uuid.uuid5(_POINT_NAMESPACE, f"{repo_id}:{entity_id}"))


def _repo_filter(repo_id: int) -> Filter:
    return Filter(must=[FieldCondition(key="repo_id", match=MatchValue(value=repo_id))])


class QdrantService:
    _client: AsyncQdrantClient | None = None
    _ready: Dict[str, int] = {}

    @classmethod
    async def initialize(cls) -> None:
        if not settings.QDRANT_URL:
            logger.warning("QDRANT_URL not set; semantic search is disabled")
            return
        client = AsyncQdrantClient(url=settings.QDRANT_URL, check_compatibility=False) if _supports_compat_flag() else AsyncQdrantClient(url=settings.QDRANT_URL)
        try:
            await client.get_collections()
        except Exception:
            await client.close()
            raise
        cls._client = client
        logger.info("Qdrant connected")

    @classmethod
    async def close(cls) -> None:
        if cls._client:
            try:
                await cls._client.close()
            except Exception:
                pass
            cls._client = None
            cls._ready = {}

    @classmethod
    def available(cls) -> bool:
        return cls._client is not None

    @classmethod
    async def _ensure_collection(cls, name: str, dim: int) -> None:
        if cls._ready.get(name) == dim:
            return
        assert cls._client is not None
        existing = {c.name for c in (await cls._client.get_collections()).collections}
        if name in existing:
            info = await cls._client.get_collection(name)
            vectors = info.config.params.vectors
            size = getattr(vectors, "size", None)
            if size is not None and size != dim:
                logger.warning(f"Recreating Qdrant collection {name}: dimension {size} -> {dim}")
                await cls._client.delete_collection(name)
                existing.discard(name)
        if name not in existing:
            await cls._client.create_collection(name, vectors_config=VectorParams(size=dim, distance=Distance.COSINE))
            try:
                await cls._client.create_payload_index(name, field_name="repo_id", field_schema=PayloadSchemaType.INTEGER)
            except Exception as e:  # pragma: no cover
                logger.debug(f"Payload index not created: {e}")
        cls._ready[name] = dim

    @classmethod
    async def replace_repository_points(cls, repo_id: int, provider: str, items: List[Dict[str, Any]], vectors: List[List[float]]) -> int:
        """Replace all indexed entities of a repository. `items` are payload dicts with an `id` key."""
        if not cls._client or not items:
            return 0
        name = collection_for(provider)
        await cls._ensure_collection(name, len(vectors[0]))
        await cls._client.delete(name, points_selector=FilterSelector(filter=_repo_filter(repo_id)))
        points = [
            PointStruct(id=point_id(repo_id, item["id"]), vector=vec, payload={**item, "repo_id": repo_id})
            for item, vec in zip(items, vectors)
        ]
        for i in range(0, len(points), 256):
            await cls._client.upsert(name, points=points[i:i + 256])
        return len(points)

    @classmethod
    async def delete_repository(cls, repo_id: int) -> None:
        if not cls._client:
            return
        for c in (await cls._client.get_collections()).collections:
            if c.name.startswith("aegis_entities_"):
                await cls._client.delete(c.name, points_selector=FilterSelector(filter=_repo_filter(repo_id)))

    @classmethod
    async def search(cls, repo_id: int, provider: str, query_vector: List[float], limit: int = 10) -> List[Dict[str, Any]]:
        if not cls._client:
            return []
        name = collection_for(provider)
        if not await cls._client.collection_exists(name):
            return []
        if hasattr(cls._client, "query_points"):
            res = await cls._client.query_points(name, query=query_vector, query_filter=_repo_filter(repo_id), limit=limit, with_payload=True)
            hits = res.points
        else:  # pragma: no cover - very old clients
            hits = await cls._client.search(name, query_vector=query_vector, query_filter=_repo_filter(repo_id), limit=limit)
        return [{"score": round(h.score, 4), **(h.payload or {})} for h in hits]

    # Legacy helpers kept for compatibility.
    @classmethod
    async def upsert_points(cls, points: list, collection: Optional[str] = None) -> None:
        if cls._client and points and collection:
            await cls._client.upsert(collection_name=collection, points=points)


def _supports_compat_flag() -> bool:
    import inspect
    return "check_compatibility" in inspect.signature(AsyncQdrantClient.__init__).parameters
