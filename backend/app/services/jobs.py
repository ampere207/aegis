"""Enqueueing analysis jobs. PENDING `analyses` rows are the durable queue consumed by app.worker."""
import logging
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Analysis, AnalysisStatus, AnalysisType, Repository
from . import events

logger = logging.getLogger(__name__)

ACTIVE = (AnalysisStatus.PENDING, AnalysisStatus.RUNNING)


async def active_job(session: AsyncSession, repo_id: int, analysis_type: str, pr_number: Optional[int] = None) -> Optional[Analysis]:
    stmt = select(Analysis).where(Analysis.repository_id == repo_id, Analysis.status.in_(ACTIVE))
    if analysis_type == AnalysisType.PR:
        stmt = stmt.where(Analysis.analysis_type == AnalysisType.PR, Analysis.pr_number == pr_number)
    else:
        stmt = stmt.where(Analysis.analysis_type.in_([AnalysisType.FULL, AnalysisType.INCREMENTAL]))
    return (await session.execute(stmt.order_by(Analysis.created_at.desc()).limit(1))).scalar_one_or_none()


async def enqueue_analysis(
    session: AsyncSession, repo: Repository, user_id: Optional[int], analysis_type: str = AnalysisType.FULL, pr_number: Optional[int] = None,
) -> Analysis:
    """Queue an analysis unless an equivalent one is already pending or running."""
    existing = await active_job(session, repo.id, analysis_type, pr_number)
    if existing is not None:
        return existing

    parent = None
    if analysis_type != AnalysisType.PR:
        parent = (
            await session.execute(
                select(Analysis.id).where(
                    Analysis.repository_id == repo.id, Analysis.status == AnalysisStatus.COMPLETED,
                    Analysis.analysis_type.in_([AnalysisType.FULL, AnalysisType.INCREMENTAL]),
                ).order_by(Analysis.created_at.desc()).limit(1)
            )
        ).scalar_one_or_none()

    analysis = Analysis(
        repository_id=repo.id, user_id=user_id, status=AnalysisStatus.PENDING, analysis_type=analysis_type,
        pr_number=pr_number, parent_id=parent, stage="queued", progress=0, attempts=0,
    )
    session.add(analysis)
    await session.commit()
    await session.refresh(analysis)

    await events.publish(repo.id, {
        "type": "progress", "stage": "queued", "message": "Analysis queued", "progress": 0,
        "analysis_id": analysis.id, "analysis_type": analysis_type, "pr_number": pr_number,
    })
    from ..worker import wake_embedded_worker
    wake_embedded_worker()
    return analysis
