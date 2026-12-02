"""Pull-request architectural review (graph delta).

1. Fetch PR metadata and unified diff.
2. Re-extract the changed files at the PR head commit.
3. Merge them over the last full scan's per-file snapshots to get the *head* graph; the snapshots alone
   form the *base* graph.
4. Diff the two: entities added/removed, routes whose authentication changed, attack paths that only
   exist at head, and rule findings that only exist at head.
5. Give the model the delta, the new findings and the most relevant diff hunks (impacted files first).
"""
import logging
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple

from ..core.config import settings
from ..services.diff_service import DiffService
from ..services.github_client import GitHubClient
from .analysis.rules import SEVERITY_ORDER, compute_attack_paths, run_rules
from .graph.model import SecurityGraph, build_security_graph
from .llm import llm_enabled, sanitize_inline
from .parser.engine import EntityType, ExtractionResult, ParserEngine
from .parser.extractors import build_extractors
from .pipeline import DatabaseSnapshotStore, SnapshotStore
from .reasoning.workflow import ReasoningWorkflow

logger = logging.getLogger(__name__)

ProgressFn = Callable[[str, str, int], Awaitable[None]]
MAX_FILES_TO_FETCH = 40


def _key(e) -> Tuple[str, str, str]:
    return (e.file_path, e.type, e.name)


def _path_key(p: Dict[str, Any]) -> Tuple:
    return (p["source"]["file_path"], p["source"]["name"], p["sink"]["file_path"], p["sink"]["name"])


class PRAnalyzer:
    """Orchestrator for pull-request security and architectural analysis."""

    def __init__(self, github_client: Optional[GitHubClient] = None, snapshot_store: Optional[SnapshotStore] = None, reasoning: Optional[ReasoningWorkflow] = None):
        self.github_client = github_client or GitHubClient()
        self.diff_service = DiffService()
        self.snapshots = snapshot_store or DatabaseSnapshotStore()
        self._reasoning = reasoning
        self.engine = ParserEngine()
        self.extractors = build_extractors(self.engine)

    async def analyze_pr(
        self, owner: str, repo: str, pr_number: int, access_token: str, repo_id: int,
        progress: Optional[ProgressFn] = None,
    ) -> Dict[str, Any]:
        async def report(stage: str, msg: str, pct: int) -> None:
            if progress:
                await progress(stage, msg, pct)

        await report("fetching", f"Fetching PR #{pr_number} from GitHub...", 10)
        pr = await self.github_client.get_pull_request(owner, repo, pr_number, access_token)
        if pr is None:
            raise ValueError(f"Pull request #{pr_number} was not found or is not accessible")
        diff_content = await self.github_client.get_pull_request_diff(owner, repo, pr_number, access_token)
        if not diff_content:
            raise ValueError("Could not fetch the PR diff")

        changed_files = self.diff_service.parse_diff(diff_content)
        await report("parsing", f"Re-extracting {len(changed_files)} changed files at {pr['head_sha'][:8]}...", 30)

        base_results = await self._load_base(repo_id)
        head_results = dict(base_results)
        changed_paths: Set[str] = set()
        fetched = 0
        for f in changed_files:
            changed_paths.add(f["path"])
            if f.get("old_path") and f["old_path"] != f["path"]:
                head_results.pop(f["old_path"], None)
            if f["status"] == "deleted":
                head_results.pop(f["path"], None)
                continue
            lang = self.engine.language_for_path(f["path"])
            if not lang or f.get("binary") or fetched >= MAX_FILES_TO_FETCH:
                continue
            content = await self.github_client.get_file_content(owner, repo, f["path"], pr["head_sha"], access_token, settings.MAX_FILE_BYTES)
            fetched += 1
            if content is None:
                continue
            tree = self.engine.parse_bytes(content, lang)
            if tree is not None:
                try:
                    head_results[f["path"]] = self.extractors[lang].extract(f["path"], tree)
                except Exception as e:
                    logger.warning(f"Extraction failed for {f['path']}: {e}")

        await report("graph", "Comparing base and head security graphs...", 50)
        base_graph = build_security_graph(base_results)
        head_graph = build_security_graph(head_results)
        delta = self._delta(base_graph, head_graph, changed_paths, changed_files)

        base_paths = compute_attack_paths(base_graph)
        head_paths = compute_attack_paths(head_graph)
        base_keys = {_path_key(p) for p in base_paths}
        new_paths = [p for p in head_paths if _path_key(p) not in base_keys and p["severity"] != "info"]

        base_titles = {f["title"] for f in run_rules(base_graph, base_paths)}
        touched_ids = delta["touched_ids"]
        new_rule_findings = []
        for f in run_rules(head_graph, head_paths):
            if f["title"] in base_titles:
                continue
            ids = set(f.get("metadata", {}).get("entity_ids", [])) | set(f.get("metadata", {}).get("path", []))
            if ids & touched_ids or f.get("file_path") in changed_paths:
                new_rule_findings.append(f)
        new_rule_findings.extend(delta["auth_findings"])

        impacted = self.diff_service.get_architectural_impact(changed_files, delta["structural_paths"])

        llm_findings: List[Dict[str, Any]] = []
        llm_error = None
        if llm_enabled():
            await report("reasoning", "AI review of the change...", 70)
            context = self._context(pr, changed_files, impacted, delta, new_paths, new_rule_findings, head_graph)
            try:
                llm_findings = await (self._reasoning or ReasoningWorkflow()).run(context, mode="pull_request")
            except Exception as e:
                logger.error(f"AI PR review failed: {e}")
                llm_error = str(e)[:500]

        for f in new_rule_findings:
            f["source"] = f.get("source", "rules")
        findings = sorted(new_rule_findings + llm_findings, key=lambda f: -SEVERITY_ORDER.get(f.get("severity", "info"), 0))
        return {
            "pr_number": pr_number,
            "pull_request": pr,
            "impacted_files": impacted,
            "findings": findings,
            "summary": self._generate_summary(impacted, findings),
            "delta": {k: v for k, v in delta.items() if k not in ("touched_ids", "auth_findings", "structural_paths")},
            "new_attack_paths": new_paths[:50],
            "files_changed": len(changed_files),
            "baseline_available": bool(base_results),
            "llm_enabled": llm_enabled(),
            "llm_error": llm_error,
        }

    async def _load_base(self, repo_id: int) -> Dict[str, ExtractionResult]:
        try:
            snapshots = await self.snapshots.load(repo_id)
        except Exception as e:
            logger.warning(f"No baseline snapshots available: {e}")
            return {}
        out = {}
        for path, (_sha, _version, result) in snapshots.items():
            try:
                out[path] = ExtractionResult.model_validate(result)
            except Exception:
                continue
        return out

    @staticmethod
    def _delta(base: SecurityGraph, head: SecurityGraph, changed_paths: Set[str], changed_files: List[Dict[str, Any]]) -> Dict[str, Any]:
        def interesting(e) -> bool:
            return e.file_path in changed_paths and e.type != EntityType.LOGIC_BLOCK

        base_by_key = {_key(e): e for e in base.entities.values() if interesting(e)}
        head_by_key = {_key(e): e for e in head.entities.values() if interesting(e)}
        added = [head_by_key[k] for k in head_by_key.keys() - base_by_key.keys()]
        removed = [base_by_key[k] for k in base_by_key.keys() - head_by_key.keys()]

        added_lines = {f["path"]: set(f["added_lines"]) for f in changed_files}
        modified = [
            e for k, e in head_by_key.items()
            if k in base_by_key and any(e.line_start <= ln <= e.line_end for ln in added_lines.get(e.file_path, ()))
        ]

        auth_findings, auth_changes = [], []
        base_routes = {(r.metadata.get("method"), r.metadata.get("path")): r for r in base.of_type(EntityType.API_ROUTE)}
        for r in head.of_type(EntityType.API_ROUTE):
            before = base_routes.get((r.metadata.get("method"), r.metadata.get("path")))
            if before is None:
                continue
            was, now = bool(before.metadata.get("auth_required")), bool(r.metadata.get("auth_required"))
            if was != now:
                auth_changes.append({"route": r.name, "file_path": r.file_path, "before": was, "after": now})
                if was and not now:
                    auth_findings.append({
                        "title": f"Authentication removed from `{r.name}`",
                        "description": (
                            f"`{r.name}` ({r.file_path}:{r.line_start}) required authentication before this change "
                            f"({before.metadata.get('auth_evidence', '')}) and no longer does ({r.metadata.get('auth_evidence', '')})."
                        ),
                        "severity": "critical", "type": "authorization", "source": "rules",
                        "file_path": r.file_path, "line_start": r.line_start,
                        "recommendation": "Restore the authentication dependency/middleware, or confirm the endpoint is intentionally public.",
                        "fingerprint": f"auth_removed:{r.metadata.get('method')}:{r.metadata.get('path')}",
                        "metadata": {"entity_ids": [r.id]},
                    })

        touched = {e.id for e in added + modified}
        touched |= head.neighborhood(touched, hops=1) if touched else set()
        new_routes = [e for e in added if e.type == EntityType.API_ROUTE]
        brief = lambda e: {"name": e.name, "type": e.type, "file_path": e.file_path, "line_start": e.line_start, "auth_required": e.metadata.get("auth_required")}
        return {
            "added": [brief(e) for e in added][:200],
            "removed": [brief(e) for e in removed][:200],
            "modified": [brief(e) for e in modified][:200],
            "new_routes": [brief(e) for e in new_routes],
            "auth_changes": auth_changes,
            "touched_ids": touched,
            "auth_findings": auth_findings,
            "structural_paths": {e.file_path for e in added + removed + modified if e.type not in (EntityType.FUNCTION, EntityType.CLASS)},
        }

    def _context(self, pr, changed_files, impacted, delta, new_paths, rule_findings, head_graph) -> str:
        budget = settings.LLM_CONTEXT_CHARS
        parts = [
            f"# Pull request #{pr['number']}: {sanitize_inline(pr['title'], 200)}\n"
            f"Author: {sanitize_inline(pr.get('author') or '?', 60)}; {pr['head_ref']} -> {pr['base_ref']}\n"
            f"Description:\n{(pr.get('body') or '')[:2000]}",
            f"# Changed files ({len(changed_files)}); architecturally impacted: {impacted}",
        ]
        lines = ["# Structural delta"]
        for label in ("new_routes", "added", "removed", "modified"):
            items = delta.get(label) or []
            if items:
                lines.append(f"## {label} ({len(items)})")
                lines.extend(
                    f"- {i['type']} {sanitize_inline(i['name'], 100)} @ {i['file_path']}:{i['line_start']}"
                    + (f" auth={i['auth_required']}" if i["type"] == EntityType.API_ROUTE else "")
                    for i in items[:60]
                )
        for c in delta.get("auth_changes", []):
            lines.append(f"- AUTH CHANGE {c['route']}: {c['before']} -> {c['after']}")
        parts.append("\n".join(lines))
        if new_paths:
            parts.append("# Attack paths that exist only after this change\n" + "\n".join(
                f"- [{p['severity']}] " + " -> ".join(sanitize_inline(n["name"], 60) for n in p["path"]) for p in new_paths[:30]
            ))
        if rule_findings:
            parts.append("# Deterministic findings on the changed code (do not repeat)\n" + "\n".join(
                f"- [{f['severity']}] {sanitize_inline(f['title'], 140)}" for f in rule_findings[:30]
            ))

        header = "\n\n".join(parts)
        remaining = max(2000, budget - len(header))
        ordered = sorted(changed_files, key=lambda f: (f["path"] not in impacted, -(f["additions"] + f["deletions"])))
        diff_parts, used = ["# Diff hunks (impacted files first)"], 0
        per_file = max(1500, remaining // max(1, min(len(ordered), 12)))
        for f in ordered:
            if used >= remaining:
                diff_parts.append(f"[... {len(ordered)} files total; remaining diffs omitted for length]")
                break
            chunk = DiffService.render_file_diff(f, min(per_file, remaining - used))
            diff_parts.append(chunk)
            used += len(chunk)
        return header + "\n\n" + "\n".join(diff_parts)

    @staticmethod
    def _generate_summary(impacted_paths: List[str], findings: List[Dict[str, Any]]) -> str:
        if not findings and not impacted_paths:
            return "This PR does not appear to impact security-relevant components."
        worst = max((f.get("severity", "info") for f in findings), key=lambda s: SEVERITY_ORDER.get(s, 0), default="none")
        return f"{len(impacted_paths)} security-relevant files changed; {len(findings)} findings (highest severity: {worst})."
