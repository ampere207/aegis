"""Shared async Redis connection (cache, task status and pub/sub)."""
import logging
from typing import Any, Optional

import redis.asyncio as redis

from ..core.config import settings

logger = logging.getLogger(__name__)


class RedisClient:
    def __init__(self) -> None:
        self.redis: Optional[redis.Redis] = None

    @property
    def available(self) -> bool:
        return self.redis is not None

    async def connect(self) -> None:
        if not settings.REDIS_URL:
            logger.warning("REDIS_URL not set; caching and cross-process events are disabled")
            return
        try:
            client = redis.from_url(settings.REDIS_URL, decode_responses=True)
            await client.ping()
            self.redis = client
            logger.info("Connected to Redis")
        except Exception as e:
            logger.error(f"Failed to connect to Redis: {e}")
            self.redis = None

    async def close(self) -> None:
        if self.redis is not None:
            await self.redis.aclose() if hasattr(self.redis, "aclose") else await self.redis.close()
            self.redis = None

    async def get(self, key: str) -> Optional[str]:
        return await self.redis.get(key) if self.redis else None

    async def set(self, key: str, value: str, expire: Optional[int] = None) -> None:
        if self.redis:
            await self.redis.set(key, value, ex=expire)

    async def delete_pattern(self, pattern: str) -> int:
        if not self.redis:
            return 0
        deleted = 0
        async for key in self.redis.scan_iter(match=pattern, count=500):
            deleted += await self.redis.delete(key)
        return deleted

    async def publish(self, channel: str, message: str) -> bool:
        if not self.redis:
            return False
        await self.redis.publish(channel, message)
        return True

    def pubsub(self) -> Any:
        return self.redis.pubsub() if self.redis else None

    async def set_task_status(self, task_id: str, status: str, metadata: dict | None = None) -> None:
        if not self.redis:
            return
        data = {"status": status, **(metadata or {})}
        await self.redis.hset(f"task:{task_id}", mapping=data)

    async def get_task_status(self, task_id: str):
        return await self.redis.hgetall(f"task:{task_id}") if self.redis else None


redis_client = RedisClient()
