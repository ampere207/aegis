"""Repository, analysis, graph, PR and search endpoints. Every per-repo route enforces ownership."""
import logging
from collections import Counter
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.cache import cached, invalidate_repo_cache
from ..core.config import settings
from ..intelligence.analysis.rules import SEVERITY_ORDER
from ..intelligence.graph.model import ALLOWED_RELATIONSHIPS, build_security_graph
from ..intelligence.parser.engine import EntityType, ExtractionResult, ParserEngine
from ..models import Analysis, AnalysisStatus, AnalysisType, FileSnapshot, Finding, PullRequest, Repository, User
from ..schemas import repository as repo_schema
from ..schemas.analysis import AnalysisOut, FindingOut
from ..services import jobs
from ..services.git_service import remove_workspace, safe_repo_file
from ..services.github_client import GitHubClient, GitHubError, valid_full_name
from ..services.github_tokens import get_user_token
from ..services.neo4j_service import Neo4jService, graph_node_id
from ..services.qdrant_service import QdrantService
from .deps import current_user, db_session, owned_repo

logger = logging.getLogger(__name__)
router = APIRouter()

REPO_ANALYSIS_TYPES = [AnalysisType.FULL, AnalysisType.INCREMENTAL]


# ---------------------------------------------------------------- helpers
async def _token_or_401(session: AsyncSession, user: User) -> str:
    token = await get_user_token(session, user.id)
    if not token:
        raise HTTPException(status_code=401, detail="GitHub connection missing; please sign in again")
    return token


def _analysis_dict(a: Analysis, counts: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    return {
        "id": a.id, "status": a.status.value, "analysis_type": a.analysis_type, "pr_number": a.pr_number,
        "stage": a.stage, "progress": a.progress, "error_message": a.error_message, "head_sha": a.head_sha,
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "started_at": a.started_at.isoformat() if a.started_at else None,
        "completed_at": a.completed_at.isoformat() if a.completed_at else None,
        "finding_counts": counts or {},
    }


async def _severity_counts(session: AsyncSession, analysis_ids: List[int]) -> Dict[int, Dict[str, int]]:
    if not analysis_ids:
        return {}
    rows = (
        await session.execute(
            select(Finding.analysis_id, Finding.severity, func.count()).where(Finding.analysis_id.in_(analysis_ids)).group_by(Finding.analysis_id, Finding.severity)
        )
    ).all()
    out: Dict[int, Dict[str, int]] = {}
    for aid, sev, n in rows:
        out.setdefault(aid, {})[sev or "info"] = n
    return out


async def _latest_completed(session: AsyncSession, repo_id: int) -> Optional[Analysis]:
    return (
        await session.execute(
            select(Analysis).where(
                Analysis.repository_id == repo_id, Analysis.status == AnalysisStatus.COMPLETED, Analysis.analysis_type.in_(REPO_ANALYSIS_TYPES)
            ).order_by(Analysis.completed_at.desc().nullslast(), Analysis.id.desc()).limit(1)
        )
    ).scalar_one_or_none()


async def _snapshot_graph(session: AsyncSession, repo_id: int):
    rows = (await session.execute(select(FileSnapshot.path, FileSnapshot.result).where(FileSnapshot.repository_id == repo_id))).all()
    results = {}
    for path, result in rows:
        try:
            results[path] = ExtractionResult.model_validate(result)
        except Exception:
            continue
    return build_security_graph(results)


def _node_payload(repo_id: int, e) -> Dict[str, Any]:
    return {
        "id": graph_node_id(repo_id, e.id), "entity_id": e.id, "label": e.name, "type": e.type, "file_path": e.file_path,
        "line_start": e.line_start, "line_end": e.line_end, "metadata": e.metadata,
    }


def _sorted_findings(findings: List[Finding]) -> List[Dict[str, Any]]:
    items = [FindingOut.model_validate(f).model_dump() for f in findings]
    items.sort(key=lambda f: (-SEVERITY_ORDER.get(f["severity"], 0), f["title"]))
    return items


# ------------------------------------------------------------ GitHub repos
@router.get("/available")
async def list_available_repos(q: str | None = None, user: User = Depends(current_user), session: AsyncSession = Depends(db_session)):
    """Repositories on GitHub the user can import."""
    token = await _token_or_401(session, user)
    repos = await GitHubClient().list_user_repos(access_token=token, q=q)
    imported = set((await session.execute(select(Repository.full_name).where(Repository.user_id == user.id))).scalars().all())
    for r in repos:
        r["imported"] = r["full_name"] in imported
    return repos


@router.get("/imported")
async def list_imported_repos(user: User = Depends(current_user), session: AsyncSession = Depends(db_session)):
    """Imported repositories with their latest analysis (single round trip for the dashboard)."""
    repos = (await session.execute(select(Repository).where(Repository.user_id == user.id).order_by(Repository.created_at.desc()))).scalars().all()
    if not repos:
        return []
    latest_ids = (
        await session.execute(
            select(func.max(Analysis.id)).where(Analysis.repository_id.in_([r.id for r in repos]), Analysis.analysis_type.in_(REPO_ANALYSIS_TYPES)).group_by(Analysis.repository_id)
        )
    ).scalars().all()
    latest = {a.repository_id: a for a in (await session.execute(select(Analysis).where(Analysis.id.in_(latest_ids)))).scalars().all()}
    counts = await _severity_counts(session, [a.id for a in latest.values()])
    return [
        {
            "id": r.id, "owner": r.owner, "name": r.name, "full_name": r.full_name, "html_url": r.html_url,
            "description": r.description, "visibility": r.visibility, "default_branch": r.default_branch,
            "latest_analysis": _analysis_dict(latest[r.id], counts.get(latest[r.id].id)) if r.id in latest else None,
        }
        for r in repos
    ]


@router.post("/import")
async def import_repo(payload: repo_schema.RepositoryIn, user: User = Depends(current_user), session: AsyncSession = Depends(db_session)):
    if not valid_full_name(payload.full_name):
        raise HTTPException(status_code=400, detail="Invalid repository name")
    token = await _token_or_401(session, user)
    owner, name = payload.full_name.split("/", 1)
    try:
        meta = await GitHubClient().get_repository(owner, name, token)
    except GitHubError as e:
        raise HTTPException(status_code=502, detail=str(e))
    if meta is None:
        raise HTTPException(status_code=404, detail="Repository not found or not accessible with your GitHub account")
    if meta.get("size_kb") and meta["size_kb"] > settings.MAX_REPO_SIZE_MB * 1024:
        raise HTTPException(status_code=413, detail=f"Repository is larger than the {settings.MAX_REPO_SIZE_MB} MB limit")

    repo = (await session.execute(select(Repository).where(Repository.user_id == user.id, Repository.full_name == meta["full_name"]))).scalar_one_or_none()
    if repo is None:
        repo = Repository(user_id=user.id, full_name=meta["full_name"], owner=meta["owner"], name=meta["name"], html_url=meta["html_url"])
        session.add(repo)
    repo.github_id = meta.get("id")
    repo.description = meta.get("description")
    repo.visibility = meta.get("visibility")
    repo.default_branch = meta.get("default_branch")
    repo.html_url = meta["html_url"]
    await session.commit()
    await session.refresh(repo)

    analysis = await jobs.enqueue_analysis(session, repo, user.id, AnalysisType.FULL)
    return {"status": "import_scheduled", "repo_id": repo.id, "analysis_id": analysis.id}


# ------------------------------------------------------------- repository
@router.get("/{repo_id}")
async def get_repository_details(repo: Repository = Depends(owned_repo), session: AsyncSession = Depends(db_session)):
    analyses = (await session.execute(select(Analysis).where(Analysis.repository_id == repo.id).order_by(Analysis.created_at.desc(), Analysis.id.desc()).limit(50))).scalars().all()
    counts = await _severity_counts(session, [a.id for a in analyses])
    return {
        "id": repo.id, "full_name": repo.full_name, "owner": repo.owner, "name": repo.name, "html_url": repo.html_url,
        "description": repo.description, "visibility": repo.visibility, "default_branch": repo.default_branch,
        "last_commit_sha": repo.last_commit_sha,
        "analyses": [_analysis_dict(a, counts.get(a.id)) for a in analyses],
    }


@router.delete("/{repo_id}")
async def delete_repository(repo: Repository = Depends(owned_repo), session: AsyncSession = Depends(db_session)):
    """Remove the repository, its analyses, graph, vectors and workspace."""
    running = (await session.execute(select(func.count()).where(Analysis.repository_id == repo.id, Analysis.status.in_(jobs.ACTIVE)))).scalar_one()
    if running:
        raise HTTPException(status_code=409, detail="An analysis is running; try again when it finishes")
    analysis_ids = select(Analysis.id).where(Analysis.repository_id == repo.id).scalar_subquery()
    await session.execute(delete(Finding).where(Finding.analysis_id.in_(analysis_ids)))
    await session.execute(Analysis.__table__.update().where(Analysis.repository_id == repo.id).values(parent_id=None, pull_request_id=None))
    await session.execute(delete(Analysis).where(Analysis.repository_id == repo.id))
    await session.execute(delete(PullRequest).where(PullRequest.repository_id == repo.id))
    await session.execute(delete(FileSnapshot).where(FileSnapshot.repository_id == repo.id))
    repo_id = repo.id
    await session.execute(delete(Repository).where(Repository.id == repo_id))
    await session.commit()
    for cleanup in (Neo4jService.delete_repository, QdrantService.delete_repository, invalidate_repo_cache):
        try:
            await cleanup(repo_id)
        except Exception as e:
            logger.warning(f"Cleanup step failed for repo {repo_id}: {e}")
    remove_workspace(repo_id)
    return {"status": "deleted", "repo_id": repo_id}


@router.get("/{repo_id}/status")
async def get_repository_status(repo: Repository = Depends(owned_repo), session: AsyncSession = Depends(db_session)):
    latest = (await session.execute(select(Analysis).where(Analysis.repository_id == repo.id).order_by(Analysis.created_at.desc(), Analysis.id.desc()).limit(1))).scalar_one_or_none()
    return {"repository_id": repo.id, "full_name": repo.full_name, "analyses": [_analysis_dict(latest)] if latest else []}


@router.get("/{repo_id}/analysis", response_model=List[AnalysisOut])
async def get_repository_analyses(repo: Repository = Depends(owned_repo), session: AsyncSession = Depends(db_session)):
    return (await session.execute(select(Analysis).where(Analysis.repository_id == repo.id).order_by(Analysis.created_at.desc()).limit(50))).scalars().all()


@router.get("/{repo_id}/analyses/{analysis_id}")
async def get_analysis(analysis_id: int, repo: Repository = Depends(owned_repo), session: AsyncSession = Depends(db_session)):
    a = await session.get(Analysis, analysis_id)
    if a is None or a.repository_id != repo.id:
        raise HTTPException(status_code=404, detail="Analysis not found")
    findings = (await session.execute(select(Finding).where(Finding.analysis_id == a.id))).scalars().all()
    counts = Counter(f.severity for f in findings)
    return {**_analysis_dict(a, dict(counts)), "summary": a.summary or {}, "findings": _sorted_findings(findings)}


@router.get("/{repo_id}/findings")
async def get_findings(analysis_id: Optional[int] = None, repo: Repository = Depends(owned_repo), session: AsyncSession = Depends(db_session)):
    """Findings of a specific analysis, or of the latest completed repository analysis."""
    if analysis_id is not None:
        a = await session.get(Analysis, analysis_id)
        if a is None or a.repository_id != repo.id:
            raise HTTPException(status_code=404, detail="Analysis not found")
    else:
        a = await _latest_completed(session, repo.id)
    if a is None:
        return {"analysis": None, "summary": {}, "findings": []}
    findings = (await session.execute(select(Finding).where(Finding.analysis_id == a.id))).scalars().all()
    return {"analysis": _analysis_dict(a, dict(Counter(f.severity for f in findings))), "summary": a.summary or {}, "findings": _sorted_findings(findings)}


@router.post("/{repo_id}/analyze")
async def trigger_analysis(repo: Repository = Depends(owned_repo), user: User = Depends(current_user), session: AsyncSession = Depends(db_session)):
    analysis = await jobs.enqueue_analysis(session, repo, user.id, AnalysisType.FULL)
    return {"status": "analysis_started", "repo_id": repo.id, "analysis_id": analysis.id}


# ----------------------------------------------------------- pull requests
@router.get("/{repo_id}/pulls")
async def list_pull_requests(state: str = Query("open", pattern="^(open|closed|all)$"), repo: Repository = Depends(owned_repo), user: User = Depends(current_user), session: AsyncSession = Depends(db_session)):
    token = await _token_or_401(session, user)
    try:
        pulls = await GitHubClient().list_pull_requests(repo.owner, repo.name, token, state)
    except GitHubError as e:
        raise HTTPException(status_code=502, detail=str(e))
    analyses = (
        await session.execute(
            select(Analysis).where(Analysis.repository_id == repo.id, Analysis.analysis_type == AnalysisType.PR).order_by(Analysis.created_at.desc())
        )
    ).scalars().all()
    latest: Dict[int, Analysis] = {}
    for a in analyses:
        latest.setdefault(a.pr_number, a)
    for p in pulls:
        a = latest.get(p["number"])
        p["latest_analysis"] = _analysis_dict(a) if a else None
    return pulls


@router.post("/{repo_id}/pr/{pr_number}/analyze")
async def trigger_pr_analysis(pr_number: int, repo: Repository = Depends(owned_repo), user: User = Depends(current_user), session: AsyncSession = Depends(db_session)):
    if pr_number <= 0:
        raise HTTPException(status_code=400, detail="Invalid pull request number")
    analysis = await jobs.enqueue_analysis(session, repo, user.id, AnalysisType.PR, pr_number)
    return {"status": "pr_analysis_started", "repo_id": repo.id, "pr_number": pr_number, "analysis_id": analysis.id}


@router.get("/{repo_id}/pr/{pr_number}/analysis")
async def get_pr_analysis(pr_number: int, repo: Repository = Depends(owned_repo), session: AsyncSession = Depends(db_session)):
    a = (
        await session.execute(
            select(Analysis).where(Analysis.repository_id == repo.id, Analysis.analysis_type == AnalysisType.PR, Analysis.pr_number == pr_number)
            .order_by(Analysis.created_at.desc()).limit(1)
        )
    ).scalar_one_or_none()
    if a is None:
        return {"analysis": None, "summary": {}, "findings": []}
    findings = (await session.execute(select(Finding).where(Finding.analysis_id == a.id))).scalars().all()
    return {"analysis": _analysis_dict(a, dict(Counter(f.severity for f in findings))), "summary": a.summary or {}, "findings": _sorted_findings(findings)}


def _pr_comment_markdown(repo: Repository, a: Analysis, findings: List[Dict[str, Any]]) -> str:
    summary = a.summary or {}
    icon = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "🔵", "info": "⚪"}
    lines = [
        f"## 🛡️ Aegis architectural security review — PR #{a.pr_number}",
        "",
        summary.get("summary") or f"{len(findings)} findings.",
        "",
    ]
    if summary.get("impacted_files"):
        lines.append("**Security-relevant files changed:** " + ", ".join(f"`{p}`" for p in summary["impacted_files"][:15]))
        lines.append("")
    if findings:
        lines += ["| Severity | Finding | Location |", "|---|---|---|"]
        for f in findings[:25]:
            loc = f"`{f['file_path']}:{f['line_start']}`" if f.get("file_path") else ""
            title = f["title"].replace("|", "\\|")
            lines.append(f"| {icon.get(f['severity'], '')} {f['severity']} | {title} | {loc} |")
        if len(findings) > 25:
            lines.append(f"\n_{len(findings) - 25} more findings in Aegis._")
    else:
        lines.append("No architectural security issues were found in this change. ✅")
    lines += ["", f"<sub>Analysed commit `{(a.head_sha or '')[:10]}` · generated by Aegis</sub>"]
    return "\n".join(lines)


@router.post("/{repo_id}/pr/{pr_number}/comment")
async def comment_on_pr(pr_number: int, payload: repo_schema.PRCommentIn, repo: Repository = Depends(owned_repo), user: User = Depends(current_user), session: AsyncSession = Depends(db_session)):
    """Post the latest completed PR review as a comment on the pull request."""
    stmt = select(Analysis).where(Analysis.repository_id == repo.id, Analysis.analysis_type == AnalysisType.PR, Analysis.pr_number == pr_number, Analysis.status == AnalysisStatus.COMPLETED)
    if payload.analysis_id:
        stmt = stmt.where(Analysis.id == payload.analysis_id)
    a = (await session.execute(stmt.order_by(Analysis.created_at.desc()).limit(1))).scalar_one_or_none()
    if a is None:
        raise HTTPException(status_code=404, detail="No completed analysis for this pull request")
    findings = _sorted_findings((await session.execute(select(Finding).where(Finding.analysis_id == a.id))).scalars().all())
    token = await _token_or_401(session, user)
    try:
        result = await GitHubClient().post_issue_comment(repo.owner, repo.name, pr_number, _pr_comment_markdown(repo, a, findings), token)
    except GitHubError as e:
        raise HTTPException(status_code=502, detail=str(e))
    return {"status": "posted", **result}


# --------------------------------------------------------- graph queries
@router.get("/{repo_id}/graph")
async def get_repo_graph(include_functions: bool = True, repo: Repository = Depends(owned_repo), session: AsyncSession = Depends(db_session)):
    async def compute():
        if Neo4jService.available():
            data = await Neo4jService.get_repository_graph(repo.id, include_functions)
            if data["nodes"]:
                return {**data, "source": "neo4j"}
        g = await _snapshot_graph(session, repo.id)
        keep = {e.id for e in g.entities.values() if e.type != EntityType.LOGIC_BLOCK and (include_functions or e.type not in (EntityType.FUNCTION, EntityType.CLASS))}
        return {
            "nodes": [_node_payload(repo.id, g.entities[i]) for i in keep],
            "edges": [
                {"id": f"e_{e.source}_{e.target}_{e.type}", "source": graph_node_id(repo.id, e.source), "target": graph_node_id(repo.id, e.target), "label": e.type, "reason": e.reason}
                for e in g.edges if e.source in keep and e.target in keep
            ],
            "source": "snapshots",
        }

    return await cached("graph", repo.id, (include_functions,), compute)


@router.get("/{repo_id}/blast-radius/{entity_id}")
async def get_blast_radius(
    entity_id: str, depth: int = Query(3, ge=1, le=8), direction: str = Query("downstream", pattern="^(downstream|upstream)$"),
    repo: Repository = Depends(owned_repo), session: AsyncSession = Depends(db_session),
):
    """Entities reachable from (downstream) or able to reach (upstream) a compromised entity."""
    async def compute():
        if Neo4jService.available():
            nodes = await Neo4jService.get_blast_radius(repo.id, entity_id, depth, direction)
            if nodes:
                return nodes
        g = await _snapshot_graph(session, repo.id)
        raw_id = entity_id.split(":", 1)[1] if entity_id.startswith(f"{repo.id}:") else entity_id
        if raw_id not in g.entities:
            return []
        seen, frontier, out = {raw_id}, [raw_id], []
        for distance in range(1, depth + 1):
            nxt = []
            for n in frontier:
                neigh = g.successors(n, ALLOWED_RELATIONSHIPS) if direction == "downstream" else g.predecessors(n, ALLOWED_RELATIONSHIPS)
                for m in neigh:
                    if m not in seen:
                        seen.add(m)
                        nxt.append(m)
                        out.append({**_node_payload(repo.id, g.entities[m]), "distance": distance})
            frontier = nxt
        return out

    nodes = await cached("blast", repo.id, (entity_id, depth, direction), compute)
    return {"entity_id": entity_id, "direction": direction, "depth": depth, "affected_nodes": nodes}


@router.get("/{repo_id}/attack-paths")
async def get_attack_paths(repo: Repository = Depends(owned_repo), session: AsyncSession = Depends(db_session)):
    """Attack paths from the latest analysis (computed in-process, mirrored in Neo4j)."""
    a = await _latest_completed(session, repo.id)
    paths = (a.summary or {}).get("attack_paths", []) if a else []
    source = "analysis"
    if not paths and Neo4jService.available():
        paths = await cached("attack_paths", repo.id, (), lambda: Neo4jService.get_attack_paths(repo.id))
        source = "neo4j"
    return {"repo_id": repo.id, "paths": paths, "source": source, "analysis_id": a.id if a else None}


# ------------------------------------------------------- code + search
@router.get("/{repo_id}/files")
async def list_files(repo: Repository = Depends(owned_repo), session: AsyncSession = Depends(db_session)):
    rows = (await session.execute(select(FileSnapshot.path, FileSnapshot.language, FileSnapshot.result).where(FileSnapshot.repository_id == repo.id).order_by(FileSnapshot.path))).all()
    out = []
    for path, lang, result in rows:
        ents = (result or {}).get("entities", [])
        risky = sum(1 for e in ents if e.get("type") in (EntityType.API_ROUTE, *EntityType.SINKS, EntityType.SECRET, EntityType.SECURITY_ISSUE))
        out.append({"path": path, "language": lang, "entities": len(ents), "risky_entities": risky})
    return out


@router.get("/{repo_id}/file")
async def get_file(path: str = Query(..., min_length=1, max_length=1000), repo: Repository = Depends(owned_repo), session: AsyncSession = Depends(db_session)):
    """Source of one file in the analysed checkout plus the entities extracted from it."""
    resolved = safe_repo_file(repo.id, path)
    if resolved is None:
        raise HTTPException(status_code=404, detail="File not found")
    if resolved.stat().st_size > settings.MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="File too large to display")
    raw = resolved.read_bytes()
    if b"\x00" in raw[:8000]:
        raise HTTPException(status_code=415, detail="Binary file")
    snap = (await session.execute(select(FileSnapshot.result).where(FileSnapshot.repository_id == repo.id, FileSnapshot.path == path))).scalar_one_or_none()
    lang = ParserEngine.get_language("." + path.rsplit(".", 1)[-1]) if "." in path else None
    return {"path": path, "language": lang, "content": raw.decode("utf-8", "replace"), "entities": (snap or {}).get("entities", [])}


@router.get("/{repo_id}/search")
async def semantic_search(q: str = Query(..., min_length=2, max_length=300), limit: int = Query(10, ge=1, le=50), repo: Repository = Depends(owned_repo), session: AsyncSession = Depends(db_session)):
    from ..intelligence.embeddings import get_embedder

    if not QdrantService.available():
        raise HTTPException(status_code=503, detail="Semantic search is unavailable (Qdrant not configured)")
    a = await _latest_completed(session, repo.id)
    provider = (a.summary or {}).get("embedding_provider") if a else None
    if not provider:
        return {"query": q, "results": [], "provider": None}
    embedder = get_embedder(provider)
    if embedder.name != provider:
        raise HTTPException(status_code=503, detail=f"The index was built with {provider}, which is not configured now; re-run the analysis")
    vector = (await embedder.embed([q]))[0]
    results = await QdrantService.search(repo.id, provider, vector, limit)
    return {"query": q, "results": results, "provider": provider}
