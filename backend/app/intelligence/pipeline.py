"""Full-repository analysis pipeline.

    scan files ─► parse/extract (incremental, cached per content hash) ─► in-memory security graph
        ─► Neo4j ─► deterministic rules + attack paths ─► embeddings → Qdrant ─► LLM reasoning

The pipeline returns findings and a summary; persisting them is the job runner's responsibility.
"""
import asyncio
import hashlib
import logging
import os
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Protocol, Tuple

from ..core.config import settings
from .analysis.rules import compute_attack_paths, run_rules
from .context import build_repository_context
from .embeddings import get_embedder
from .graph.model import SecurityGraph, build_security_graph
from .llm import llm_enabled
from .parser.engine import EXTRACTOR_VERSION, EntityType, ExtractionResult, ParserEngine
from .parser.extractors import build_extractors
from .reasoning.workflow import ReasoningWorkflow

logger = logging.getLogger(__name__)

ProgressFn = Callable[[str, str, int], Awaitable[None]]

SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "vendor", "venv", ".venv", "env", "__pycache__", "dist", "build",
    ".next", ".nuxt", "out", "coverage", "site-packages", "third_party", "bower_components", ".tox", ".mypy_cache",
    ".pytest_cache", "target", ".terraform", ".idea", ".vscode",
}
MINIFIED_HINTS = (".min.js", ".bundle.js", "-bundle.js", ".chunk.js")


class SnapshotStore(Protocol):
    async def load(self, repo_id: int) -> Dict[str, Tuple[str, str, Dict[str, Any]]]: ...
    async def save(self, repo_id: int, changed: Dict[str, Tuple[str, str, Dict[str, Any]]], present: set) -> None: ...


class DatabaseSnapshotStore:
    """FileSnapshot rows in PostgreSQL."""

    async def load(self, repo_id: int) -> Dict[str, Tuple[str, str, Dict[str, Any]]]:
        from sqlalchemy import select
        from ..core.db import session_scope
        from ..models import FileSnapshot

        async with session_scope() as session:
            rows = (await session.execute(select(FileSnapshot).where(FileSnapshot.repository_id == repo_id))).scalars().all()
            return {r.path: (r.sha256, r.extractor_version, r.result) for r in rows}

    async def save(self, repo_id: int, changed: Dict[str, Tuple[str, str, Dict[str, Any]]], present: set) -> None:
        from sqlalchemy import delete, select
        from ..core.db import session_scope
        from ..models import FileSnapshot

        async with session_scope() as session:
            existing = {
                r.path: r for r in (await session.execute(select(FileSnapshot).where(FileSnapshot.repository_id == repo_id))).scalars().all()
            }
            for path, (sha, version, result) in changed.items():
                row = existing.get(path)
                if row is None:
                    session.add(FileSnapshot(repository_id=repo_id, path=path, sha256=sha, language=result.get("language"), extractor_version=version, result=result))
                else:
                    row.sha256, row.extractor_version, row.result, row.language = sha, version, result, result.get("language")
            stale = [p for p in existing if p not in present]
            if stale:
                await session.execute(delete(FileSnapshot).where(FileSnapshot.repository_id == repo_id, FileSnapshot.path.in_(stale)))
            await session.commit()


class MemorySnapshotStore:
    def __init__(self) -> None:
        self.data: Dict[int, Dict[str, Tuple[str, str, Dict[str, Any]]]] = {}

    async def load(self, repo_id: int):
        return dict(self.data.get(repo_id, {}))

    async def save(self, repo_id: int, changed, present) -> None:
        current = self.data.setdefault(repo_id, {})
        current.update(changed)
        for p in [p for p in current if p not in present]:
            del current[p]


@dataclass
class PipelineResult:
    findings: List[Dict[str, Any]] = field(default_factory=list)
    summary: Dict[str, Any] = field(default_factory=dict)
    graph: Optional[SecurityGraph] = None


@dataclass
class ScanResult:
    results: Dict[str, ExtractionResult]
    changed: Dict[str, Tuple[str, str, Dict[str, Any]]]
    present: set
    reused: int
    parsed: int
    failed: List[str]
    skipped: int


def iter_source_files(root: str):
    """Yield (abs_path, rel_path) for analysable files, refusing symlinks and paths escaping `root`."""
    real_root = os.path.realpath(root)
    count = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".") and not os.path.islink(os.path.join(dirpath, d))]
        for name in filenames:
            abs_path = os.path.join(dirpath, name)
            if os.path.islink(abs_path) or name.endswith(MINIFIED_HINTS):
                continue
            real = os.path.realpath(abs_path)
            if not real.startswith(real_root + os.sep):
                continue
            count += 1
            if count > settings.MAX_FILES:
                return
            yield abs_path, os.path.relpath(abs_path, root).replace(os.sep, "/")


class AnalysisPipeline:
    def __init__(
        self,
        repo_id: int,
        repo_path: str,
        *,
        repo_name: Optional[str] = None,
        owner: Optional[str] = None,
        progress: Optional[ProgressFn] = None,
        snapshot_store: Optional[SnapshotStore] = None,
        reasoning: Optional[ReasoningWorkflow] = None,
    ):
        self.repo_id = repo_id
        self.repo_path = repo_path
        self.repo_name = repo_name or f"repository-{repo_id}"
        self.owner = owner or (self.repo_name.split("/")[0] if "/" in self.repo_name else "")
        self.progress = progress
        self.snapshots = snapshot_store or DatabaseSnapshotStore()
        self._reasoning = reasoning
        self.parser_engine = ParserEngine()
        self.extractors = build_extractors(self.parser_engine)

    async def _report(self, stage: str, message: str, pct: int) -> None:
        logger.info(f"[repo {self.repo_id}] {stage}: {message}")
        if self.progress:
            try:
                await self.progress(stage, message, pct)
            except Exception as e:  # progress must never break analysis
                logger.warning(f"Progress callback failed: {e}")

    # ------------------------------------------------------------ scanning
    def _scan(self, cached: Dict[str, Tuple[str, str, Dict[str, Any]]]) -> ScanResult:
        results: Dict[str, ExtractionResult] = {}
        changed: Dict[str, Tuple[str, str, Dict[str, Any]]] = {}
        present: set = set()
        reused = parsed = skipped = 0
        failed: List[str] = []
        for abs_path, rel in iter_source_files(self.repo_path):
            lang = self.parser_engine.language_for_path(rel)
            if not lang:
                continue
            try:
                if os.path.getsize(abs_path) > settings.MAX_FILE_BYTES:
                    skipped += 1
                    continue
                with open(abs_path, "rb") as f:
                    content = f.read()
            except OSError:
                continue
            present.add(rel)
            sha = hashlib.sha256(content).hexdigest()
            hit = cached.get(rel)
            if hit and hit[0] == sha and hit[1] == EXTRACTOR_VERSION:
                try:
                    results[rel] = ExtractionResult.model_validate(hit[2])
                    reused += 1
                    continue
                except Exception:
                    pass
            try:
                tree = self.parser_engine.parse_bytes(content, lang)
                if tree is None:
                    failed.append(rel)
                    continue
                res = self.extractors[lang].extract(rel, tree)
            except Exception as e:
                logger.error(f"Extraction failed for {rel}: {e}")
                failed.append(rel)
                continue
            results[rel] = res
            parsed += 1
            changed[rel] = (sha, EXTRACTOR_VERSION, {**res.model_dump(), "language": lang})
        return ScanResult(results, changed, present, reused, parsed, failed, skipped)

    # ----------------------------------------------------------------- run
    async def run(self) -> PipelineResult:
        if not os.path.isdir(self.repo_path):
            raise FileNotFoundError(f"Repository workspace not found: {self.repo_path}")

        await self._report("parsing", "Parsing source files with Tree-sitter...", 15)
        try:
            cached = await self.snapshots.load(self.repo_id)
        except Exception as e:
            logger.warning(f"Snapshot cache unavailable, parsing everything: {e}")
            cached = {}
        scan = await asyncio.to_thread(self._scan, cached)
        try:
            await self.snapshots.save(self.repo_id, scan.changed, scan.present)
        except Exception as e:
            logger.warning(f"Could not save file snapshots: {e}")
        await self._report("parsing", f"Parsed {scan.parsed} files, reused {scan.reused} unchanged, {len(scan.failed)} failed", 35)

        graph = await asyncio.to_thread(build_security_graph, scan.results)
        await self._report("graph", f"Built security graph: {len(graph.entities)} entities, {len(graph.edges)} edges", 45)
        from ..services.neo4j_service import Neo4jService
        graph_stored = False
        if Neo4jService.available():
            try:
                await Neo4jService.replace_repository_graph(self.repo_id, self.repo_name, self.owner, graph)
                graph_stored = True
            except Exception as e:
                logger.error(f"Neo4j write failed: {e}")

        await self._report("rules", "Tracing attack paths and running security rules...", 55)
        attack_paths = compute_attack_paths(graph)
        rule_findings = run_rules(graph, attack_paths)

        await self._report("indexing", "Indexing entities for semantic search...", 65)
        embedding_provider = await self._index(graph, scan)

        llm_findings: List[Dict[str, Any]] = []
        llm_error = None
        if llm_enabled():
            await self._report("reasoning", "AI architectural reasoning with Gemini...", 75)
            try:
                context = build_repository_context(graph, attack_paths, rule_findings, self.repo_name, settings.LLM_CONTEXT_CHARS)
                reasoning = self._reasoning or ReasoningWorkflow()
                llm_findings = await reasoning.run(context, mode="repository")
            except Exception as e:
                logger.error(f"AI reasoning failed: {e}")
                llm_error = str(e)[:500]

        counts = Counter(e.type for e in graph.entities.values())
        languages = Counter(self.parser_engine.language_for_path(p) or "unknown" for p in scan.present)
        routes = graph.of_type(EntityType.API_ROUTE)
        summary = {
            "files_analyzed": len(scan.present),
            "files_parsed": scan.parsed,
            "files_reused": scan.reused,
            "files_failed": len(scan.failed),
            "files_skipped_large": scan.skipped,
            "incremental": scan.reused > 0,
            "languages": dict(languages),
            "entity_counts": dict(counts),
            "edges": len(graph.edges),
            "routes": len(routes),
            "unauthenticated_routes": sum(1 for r in routes if not r.metadata.get("auth_required")),
            "attack_paths": [p for p in attack_paths if p["severity"] != "info"][:100],
            "graph_stored": graph_stored,
            "embedding_provider": embedding_provider,
            "llm_enabled": llm_enabled(),
            "llm_error": llm_error,
            "llm_findings": len(llm_findings),
            "rule_findings": len(rule_findings),
        }
        return PipelineResult(findings=rule_findings + llm_findings, summary=summary, graph=graph)

    async def _index(self, graph: SecurityGraph, scan: ScanResult) -> Optional[str]:
        from ..services.qdrant_service import QdrantService

        if not QdrantService.available():
            return None
        items = []
        for e in graph.entities.values():
            if e.type == EntityType.LOGIC_BLOCK:
                continue
            snippet = self._snippet(e.file_path, e.line_start, e.line_end)
            text = f"{e.type.replace('_', ' ')} {e.name} in {e.file_path}. {snippet}"
            items.append((text, {
                "id": e.id, "name": e.name, "type": e.type, "file_path": e.file_path,
                "line_start": e.line_start, "line_end": e.line_end, "snippet": snippet[:400],
            }))
        if not items:
            return None
        items = items[:5000]
        embedder = get_embedder()
        try:
            vectors = await embedder.embed([t for t, _ in items])
        except Exception as e:
            logger.warning(f"Embedding with {embedder.name} failed ({e}); falling back to local embeddings")
            embedder = get_embedder("local-hash-384")
            vectors = await embedder.embed([t for t, _ in items])
        try:
            await QdrantService.replace_repository_points(self.repo_id, embedder.name, [p for _, p in items], vectors)
            return embedder.name
        except Exception as e:
            logger.error(f"Qdrant indexing failed: {e}")
            return None

    def _snippet(self, rel_path: str, start: int, end: int, max_lines: int = 12) -> str:
        try:
            with open(os.path.join(self.repo_path, rel_path), "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
            return "".join(lines[start - 1:min(end, start - 1 + max_lines)]).strip()
        except OSError:
            return ""
