"""Redis-backed response caching keyed per repository, with explicit invalidation."""
import functools
import hashlib
import json
import logging
from typing import Any, Awaitable, Callable

from ..services.redis_client import redis_client

logger = logging.getLogger(__name__)

_PREFIX = "aegis:cache"


def cache_key(namespace: str, repo_id: int, *parts: Any) -> str:
    # hashlib (not hash()) so keys are stable across processes and restarts.
    digest = hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:24]
    return f"{_PREFIX}:repo:{repo_id}:{namespace}:{digest}"


async def cached(namespace: str, repo_id: int, parts: tuple, compute: Callable[[], Awaitable[Any]], expire: int = 1800) -> Any:
    """Return a cached JSON-serializable value, computing and storing it on a miss."""
    key = cache_key(namespace, repo_id, *parts)
    if redis_client.available:
        try:
            hit = await redis_client.get(key)
            if hit is not None:
                return json.loads(hit)
        except Exception as e:
            logger.warning(f"Cache read failed for {key}: {e}")
    value = await compute()
    if redis_client.available:
        try:
            await redis_client.set(key, json.dumps(value, default=str), expire)
        except Exception as e:
            logger.warning(f"Cache write failed for {key}: {e}")
    return value


async def invalidate_repo_cache(repo_id: int) -> None:
    try:
        await redis_client.delete_pattern(f"{_PREFIX}:repo:{repo_id}:*")
    except Exception as e:
        logger.warning(f"Cache invalidation failed for repo {repo_id}: {e}")


def cache_response(namespace: str, expire: int = 1800):
    """Decorator for async functions whose first argument is `repo_id`."""
    def decorator(func: Callable[..., Awaitable[Any]]):
        @functools.wraps(func)
        async def wrapper(repo_id: int, *args: Any, **kwargs: Any) -> Any:
            return await cached(namespace, repo_id, (args, kwargs), lambda: func(repo_id, *args, **kwargs), expire)
        return wrapper
    return decorator
