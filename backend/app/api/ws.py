"""Authenticated WebSocket for live analysis progress."""
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from sqlalchemy import select

from ..core.config import settings
from ..core.db import session_scope
from ..models import Analysis, AnalysisStatus, Repository
from ..services.events import manager
from .deps import SESSION_COOKIE, user_from_token

logger = logging.getLogger(__name__)
router = APIRouter()


def _origin_allowed(origin: str | None) -> bool:
    # Browsers always send Origin on WebSocket handshakes; rejecting foreign origins blocks
    # cross-site WebSocket hijacking with the user's cookie.
    return origin is None or origin.rstrip("/") in settings.allowed_origins


@router.websocket("/ws/analysis/{repo_id}")
async def analysis_websocket(websocket: WebSocket, repo_id: int):
    if not _origin_allowed(websocket.headers.get("origin")):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    async with session_scope() as session:
        user = await user_from_token(session, websocket.cookies.get(SESSION_COOKIE))
        repo = await session.get(Repository, repo_id) if user else None
        if user is None or repo is None or repo.user_id != user.id:
            await websocket.close(code=4403)
            return
        active = (
            await session.execute(
                select(Analysis).where(Analysis.repository_id == repo_id, Analysis.status.in_([AnalysisStatus.PENDING, AnalysisStatus.RUNNING]))
                .order_by(Analysis.created_at.desc())
            )
        ).scalars().all()

    await websocket.accept()
    await manager.connect(websocket, repo_id)
    try:
        # Late joiners immediately learn about work already in flight.
        for a in active:
            await websocket.send_json({
                "type": "snapshot", "stage": a.stage or a.status.value, "progress": a.progress or 0,
                "message": f"Analysis {a.status.value}", "analysis_id": a.id, "analysis_type": a.analysis_type,
                "pr_number": a.pr_number, "repo_id": repo_id,
            })
        while True:
            await websocket.receive_text()  # keep-alive; clients may send pings
    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect(websocket, repo_id)
