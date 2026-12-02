"""Startup/shutdown of shared infrastructure, used by both the API and the standalone worker."""
import asyncio
import logging

from ..core import db
from ..core.config import settings
from ..core.schema import upgrade_schema
from .events import event_listener
from .neo4j_service import Neo4jService
from .qdrant_service import QdrantService
from .redis_client import redis_client

logger = logging.getLogger(__name__)


async def _retry(name: str, fn, attempts: int = 10, delay: float = 3.0, required: bool = True) -> None:
    for i in range(attempts):
        try:
            await fn()
            return
        except Exception as e:
            if i == attempts - 1:
                if required:
                    raise
                logger.error(f"{name} unavailable, continuing without it: {e}")
                return
            logger.warning(f"{name} not ready ({e}); retrying in {delay}s")
            await asyncio.sleep(delay)


async def _init_db() -> None:
    async with db.engine.begin() as conn:
        await conn.run_sync(upgrade_schema)


async def startup_services(start_listener: bool = True) -> None:
    settings.validate_runtime()
    await _retry("PostgreSQL", _init_db)
    await redis_client.connect()
    await _retry("Neo4j", Neo4jService.initialize, required=False)
    await _retry("Qdrant", QdrantService.initialize, required=False)
    if start_listener:
        event_listener.start()


async def shutdown_services() -> None:
    await event_listener.stop()
    await Neo4jService.close()
    await QdrantService.close()
    await redis_client.close()
    await db.engine.dispose()
