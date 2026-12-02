"""Durable analysis worker.

Jobs are rows in `analyses` with status PENDING. Workers claim one with
`SELECT ... FOR UPDATE SKIP LOCKED`, so any number of worker processes (or the API's embedded worker)
can run concurrently without double-processing. A heartbeat column lets crashed jobs be detected and
re-queued (up to JOB_MAX_ATTEMPTS) on the next sweep, so a backend restart never loses work.

Run standalone with:  python -m app.worker
"""
import asyncio
import logging
import signal
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import select, update

from .core.cache import invalidate_repo_cache
from .core.config import settings
from .core.db import session_scope
from .models import Analysis, AnalysisStatus, AnalysisType, Finding, PullRequest, Repository
from .services import events
from .services.git_service import GitSyncError, sync_repository, workspace_path
from .services.github_tokens import get_user_token

logger = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 15
EVENT_FINDINGS_LIMIT = 200


def _now() -> datetime:
    return datetime.utcnow()


async def recover_stale_jobs() -> int:
    """Re-queue RUNNING jobs whose worker stopped heart-beating; fail them after too many attempts."""
    cutoff = _now() - timedelta(seconds=settings.JOB_STALE_SECONDS)
    async with session_scope() as session:
        stale = (
            await session.execute(
                select(Analysis).where(
                    Analysis.status == AnalysisStatus.RUNNING,
                    ((Analysis.heartbeat_at.is_(None)) & (Analysis.created_at < cutoff)) | (Analysis.heartbeat_at < cutoff),
                ).with_for_update(skip_locked=True)
            )
        ).scalars().all()
        for a in stale:
            if (a.attempts or 0) >= settings.JOB_MAX_ATTEMPTS:
                a.status, a.stage = AnalysisStatus.FAILED, "failed"
                a.error_message = "Worker stopped responding too many times"
                a.completed_at = _now()
            else:
                a.status, a.stage = AnalysisStatus.PENDING, "queued"
        await session.commit()
        if stale:
            logger.warning(f"Recovered {len(stale)} stale analysis job(s)")
        return len(stale)


async def claim_next_job() -> Optional[int]:
    async with session_scope() as session:
        job = (
            await session.execute(
                select(Analysis).where(Analysis.status == AnalysisStatus.PENDING)
                .order_by(Analysis.created_at, Analysis.id).limit(1).with_for_update(skip_locked=True)
            )
        ).scalar_one_or_none()
        if job is None:
            return None
        job.status = AnalysisStatus.RUNNING
        job.attempts = (job.attempts or 0) + 1
        job.started_at = job.heartbeat_at = _now()
        job.stage, job.progress, job.error_message = "starting", 5, None
        await session.commit()
        return job.id


class JobRunner:
    """Executes one claimed analysis job end to end."""

    def __init__(self, analysis_id: int):
        self.analysis_id = analysis_id
        self.repo_id: Optional[int] = None
        self.analysis_type = AnalysisType.FULL
        self.pr_number: Optional[int] = None

    async def _set(self, **fields: Any) -> None:
        async with session_scope() as session:
            await session.execute(update(Analysis).where(Analysis.id == self.analysis_id).values(**fields))
            await session.commit()

    async def progress(self, stage: str, message: str, pct: int) -> None:
        await self._set(stage=stage, progress=pct, heartbeat_at=_now())
        await events.publish(self.repo_id, {
            "type": "progress", "stage": stage, "message": message, "progress": pct,
            "analysis_id": self.analysis_id, "analysis_type": self.analysis_type, "pr_number": self.pr_number,
        })

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            try:
                await self._set(heartbeat_at=_now())
            except Exception as e:
                logger.warning(f"Heartbeat failed for analysis {self.analysis_id}: {e}")

    async def run(self) -> None:
        async with session_scope() as session:
            analysis = await session.get(Analysis, self.analysis_id)
            repo = await session.get(Repository, analysis.repository_id) if analysis else None
            if analysis is None or repo is None:
                logger.error(f"Analysis {self.analysis_id} or its repository no longer exists")
                return
            self.repo_id = repo.id
            self.analysis_type = analysis.analysis_type or AnalysisType.FULL
            self.pr_number = analysis.pr_number
            token = await get_user_token(session, analysis.user_id or repo.user_id) if (analysis.user_id or repo.user_id) else None
            repo_info = {"id": repo.id, "full_name": repo.full_name, "owner": repo.owner, "name": repo.name, "default_branch": repo.default_branch}

        heartbeat = asyncio.create_task(self._heartbeat())
        try:
            await events.publish(self.repo_id, {
                "type": "progress", "stage": "started", "message": "Analysis started", "progress": 5,
                "analysis_id": self.analysis_id, "analysis_type": self.analysis_type, "pr_number": self.pr_number,
            })
            if self.analysis_type == AnalysisType.PR:
                findings, summary, extra = await self._run_pr(repo_info, token)
            else:
                findings, summary, extra = await self._run_full(repo_info, token)
            await self._persist(findings, summary, extra)
            await invalidate_repo_cache(self.repo_id)
            await events.publish(self.repo_id, {
                "type": "completed", "stage": "completed", "progress": 100,
                "message": f"Analysis completed with {len(findings)} findings",
                "analysis_id": self.analysis_id, "analysis_type": self.analysis_type, "pr_number": self.pr_number,
                "findings": findings[:EVENT_FINDINGS_LIMIT], "impacted_files": summary.get("impacted_files", []),
                "summary": {k: v for k, v in summary.items() if k not in ("attack_paths", "new_attack_paths", "delta")},
            })
        except Exception as e:
            logger.exception(f"Analysis {self.analysis_id} failed")
            message = str(e)[:1000] or e.__class__.__name__
            await self._set(status=AnalysisStatus.FAILED, stage="failed", error_message=message, completed_at=_now())
            await events.publish(self.repo_id, {
                "type": "failed", "stage": "failed", "message": f"Analysis failed: {message}",
                "analysis_id": self.analysis_id, "analysis_type": self.analysis_type, "pr_number": self.pr_number,
            })
        finally:
            heartbeat.cancel()

    async def _run_full(self, repo: Dict[str, Any], token: Optional[str]):
        from .intelligence.pipeline import AnalysisPipeline
        from .services.neo4j_service import Neo4jService

        await self.progress("cloning", f"Syncing {repo['full_name']} from GitHub...", 8)
        try:
            head_sha = await sync_repository(repo["id"], repo["full_name"], repo.get("default_branch"), token)
        except GitSyncError as e:
            raise RuntimeError(f"Could not fetch repository: {e}") from e
        await self._set(head_sha=head_sha)
        if Neo4jService.available():
            await Neo4jService.create_repository_node(repo["id"], repo["full_name"], repo["owner"])

        pipeline = AnalysisPipeline(repo["id"], str(workspace_path(repo["id"])), repo_name=repo["full_name"], owner=repo["owner"], progress=self.progress)
        result = await pipeline.run()
        summary = {**result.summary, "head_sha": head_sha}
        analysis_type = AnalysisType.INCREMENTAL if summary.get("incremental") else AnalysisType.FULL
        return result.findings, summary, {"analysis_type": analysis_type, "last_commit_sha": head_sha}

    async def _run_pr(self, repo: Dict[str, Any], token: Optional[str]):
        from .intelligence.pr_analyzer import PRAnalyzer

        if not token:
            raise RuntimeError("No GitHub token on file for this user; sign in again")
        result = await PRAnalyzer().analyze_pr(repo["owner"], repo["name"], self.pr_number, token, repo["id"], progress=self.progress)
        summary = {
            "pr_title": result["pull_request"]["title"], "summary": result["summary"], "impacted_files": result["impacted_files"],
            "delta": result["delta"], "new_attack_paths": result["new_attack_paths"], "files_changed": result["files_changed"],
            "baseline_available": result["baseline_available"], "llm_enabled": result["llm_enabled"], "llm_error": result["llm_error"],
            "head_sha": result["pull_request"]["head_sha"],
        }
        return result["findings"], summary, {"pull_request": result["pull_request"]}

    async def _persist(self, findings: List[Dict[str, Any]], summary: Dict[str, Any], extra: Dict[str, Any]) -> None:
        async with session_scope() as session:
            analysis = await session.get(Analysis, self.analysis_id)
            pr_meta = extra.get("pull_request")
            if pr_meta:
                pr = (
                    await session.execute(
                        select(PullRequest).where(PullRequest.repository_id == self.repo_id, PullRequest.github_pr_number == pr_meta["number"])
                    )
                ).scalar_one_or_none()
                if pr is None:
                    pr = PullRequest(repository_id=self.repo_id, github_pr_number=pr_meta["number"])
                    session.add(pr)
                pr.title, pr.state = pr_meta["title"][:500], pr_meta["state"]
                pr.base_ref, pr.head_ref, pr.head_sha = pr_meta["base_ref"], pr_meta["head_ref"], pr_meta["head_sha"]
                pr.author, pr.html_url = pr_meta.get("author"), pr_meta.get("html_url")
                await session.flush()
                analysis.pull_request_id = pr.id
            if extra.get("analysis_type"):
                analysis.analysis_type = extra["analysis_type"]
            if extra.get("last_commit_sha"):
                repo = await session.get(Repository, self.repo_id)
                repo.last_commit_sha = extra["last_commit_sha"]
            for f in findings:
                session.add(Finding(
                    analysis_id=analysis.id,
                    title=str(f.get("title", "Untitled finding"))[:500],
                    description=str(f.get("description", ""))[:8000],
                    severity=f.get("severity", "medium"),
                    type=f.get("type", "architectural"),
                    source=f.get("source"),
                    file_path=f.get("file_path"),
                    line_start=f.get("line_start"),
                    recommendation=f.get("recommendation"),
                    fingerprint=f.get("fingerprint"),
                    extra_data={k: v for k, v in f.items() if k in ("metadata", "related_entities")},
                ))
            analysis.summary = summary
            analysis.status = AnalysisStatus.COMPLETED
            analysis.stage, analysis.progress = "completed", 100
            analysis.head_sha = summary.get("head_sha") or analysis.head_sha
            analysis.completed_at = _now()
            await session.commit()


class Worker:
    def __init__(self, concurrency: int = 1):
        self.concurrency = max(1, concurrency)
        self._tasks: List[asyncio.Task] = []
        self._wake = asyncio.Event()
        self._stopping = False

    def wake(self) -> None:
        self._wake.set()

    def start(self) -> None:
        self._tasks = [asyncio.create_task(self._loop(i), name=f"aegis-worker-{i}") for i in range(self.concurrency)]

    async def stop(self) -> None:
        self._stopping = True
        self._wake.set()
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        self._tasks = []

    async def _loop(self, index: int) -> None:
        last_sweep = 0.0
        loop = asyncio.get_running_loop()
        while not self._stopping:
            try:
                if index == 0 and loop.time() - last_sweep > 30:
                    await recover_stale_jobs()
                    last_sweep = loop.time()
                job_id = await claim_next_job()
                if job_id is not None:
                    logger.info(f"Worker {index} picked up analysis {job_id}")
                    await JobRunner(job_id).run()
                    continue
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"Worker loop error: {e}")
                await asyncio.sleep(5)
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=settings.WORKER_POLL_SECONDS)
            except asyncio.TimeoutError:
                pass


_embedded: Optional[Worker] = None


def start_embedded_worker() -> Worker:
    global _embedded
    _embedded = Worker(settings.WORKER_CONCURRENCY)
    _embedded.start()
    return _embedded


async def stop_embedded_worker() -> None:
    global _embedded
    if _embedded is not None:
        await _embedded.stop()
        _embedded = None


def wake_embedded_worker() -> None:
    if _embedded is not None:
        _embedded.wake()


async def _main() -> None:
    from .services.lifecycle import shutdown_services, startup_services
    from .utils.logger import setup_logging

    setup_logging()
    await startup_services(start_listener=False)
    worker = Worker(settings.WORKER_CONCURRENCY)
    worker.start()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # pragma: no cover
            pass
    logger.info(f"Aegis worker started (concurrency={worker.concurrency})")
    await stop.wait()
    await worker.stop()
    await shutdown_services()


if __name__ == "__main__":
    asyncio.run(_main())
