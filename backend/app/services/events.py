"""Analysis progress events.

Workers publish events to Redis (`aegis:analysis:<repo_id>`); every API instance subscribes and
forwards them to its own WebSocket clients. This lets workers run in separate processes and lets the
API scale horizontally. Without Redis, events are delivered in-process only.
"""
import asyncio
import json
import logging
from typing import Dict, List, Optional

from fastapi import WebSocket

from .redis_client import redis_client

logger = logging.getLogger(__name__)

CHANNEL_PREFIX = "aegis:analysis:"


class ConnectionManager:
    """WebSocket connections local to this process, keyed by repository id."""

    def __init__(self) -> None:
        self.active_connections: Dict[int, List[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, repo_id: int) -> None:
        self.active_connections.setdefault(repo_id, []).append(websocket)

    def disconnect(self, websocket: WebSocket, repo_id: int) -> None:
        conns = self.active_connections.get(repo_id, [])
        if websocket in conns:
            conns.remove(websocket)
        if not conns:
            self.active_connections.pop(repo_id, None)

    async def broadcast(self, repo_id: int, message: dict) -> None:
        payload = json.dumps(message, default=str)
        for connection in list(self.active_connections.get(repo_id, [])):
            try:
                await connection.send_text(payload)
            except Exception:
                self.disconnect(connection, repo_id)


manager = ConnectionManager()


async def publish(repo_id: int, message: dict) -> None:
    """Publish a progress event for a repository to every connected client, on any instance."""
    message = {**message, "repo_id": repo_id}
    try:
        if await redis_client.publish(f"{CHANNEL_PREFIX}{repo_id}", json.dumps(message, default=str)):
            return
    except Exception as e:
        logger.warning(f"Redis publish failed, delivering locally: {e}")
    await manager.broadcast(repo_id, message)


class EventListener:
    """Background task relaying Redis pub/sub messages to local WebSockets."""

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None

    def start(self) -> None:
        if redis_client.available and self._task is None:
            self._task = asyncio.create_task(self._run(), name="aegis-event-listener")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    async def _run(self) -> None:
        while True:
            pubsub = redis_client.pubsub()
            if pubsub is None:
                return
            try:
                await pubsub.psubscribe(f"{CHANNEL_PREFIX}*")
                async for msg in pubsub.listen():
                    if msg.get("type") != "pmessage":
                        continue
                    try:
                        repo_id = int(str(msg["channel"]).rsplit(":", 1)[-1])
                        await manager.broadcast(repo_id, json.loads(msg["data"]))
                    except (ValueError, KeyError) as e:
                        logger.warning(f"Dropping malformed event: {e}")
            except asyncio.CancelledError:
                await pubsub.aclose() if hasattr(pubsub, "aclose") else await pubsub.close()
                raise
            except Exception as e:
                logger.error(f"Event listener error, reconnecting in 2s: {e}")
                await asyncio.sleep(2)


event_listener = EventListener()
