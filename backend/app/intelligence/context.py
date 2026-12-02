"""Builds the bounded, prioritized context the LLM reasons over."""
from collections import Counter
from typing import Any, Dict, List

from .analysis.rules import risk_score
from .graph.model import SecurityGraph
from .llm import sanitize_inline
from .parser.engine import EntityType


def _loc(e) -> str:
    return f"{sanitize_inline(e.file_path, 120)}:{e.line_start}"


def build_repository_context(
    graph: SecurityGraph,
    attack_paths: List[Dict[str, Any]],
    rule_findings: List[Dict[str, Any]],
    repo_name: str,
    budget: int,
) -> str:
    entities = [e for e in graph.entities.values() if e.type != EntityType.LOGIC_BLOCK]
    ranked = sorted(entities, key=lambda e: -risk_score(e, graph))
    counts = Counter(e.type for e in entities)
    languages = Counter(e.metadata.get("language", "?") for e in entities)
    files = {e.file_path for e in entities}

    sections: List[str] = []
    sections.append(
        f"# Repository: {sanitize_inline(repo_name)}\n"
        f"Files with extracted entities: {len(files)}; languages: {dict(languages)}\n"
        f"Entity counts: {dict(counts)}\nCall-graph edges: {len(graph.edges)}"
    )

    routes = sorted(graph.of_type(EntityType.API_ROUTE), key=lambda r: (bool(r.metadata.get("auth_required")), r.name))
    lines = ["# Entry points (method path | auth | handler | location | auth evidence)"]
    for r in routes[:120]:
        m = r.metadata
        lines.append(
            f"- {sanitize_inline(r.name)} | {'AUTH' if m.get('auth_required') else 'PUBLIC'} | "
            f"{sanitize_inline(m.get('handler') or '?', 60)} | {_loc(r)} | {sanitize_inline(m.get('auth_evidence', ''), 80)}"
        )
    sections.append("\n".join(lines))

    if attack_paths:
        lines = ["# Reachability: route -> ... -> sink (computed from the call graph)"]
        for p in attack_paths[:60]:
            chain = " -> ".join(sanitize_inline(n["name"], 60) for n in p["path"])
            lines.append(f"- [{p['severity']}] {'auth' if p['authenticated'] else 'PUBLIC'}: {chain} ({p['label']})")
        sections.append("\n".join(lines))

    if rule_findings:
        lines = ["# Already reported by deterministic rules (do not repeat; go deeper)"]
        for f in rule_findings[:50]:
            lines.append(f"- [{f['severity']}] {sanitize_inline(f['title'], 140)}")
        sections.append("\n".join(lines))

    lines = ["# Highest-risk entities (type | name | location | key metadata)"]
    for e in ranked[:200]:
        if e.type == EntityType.API_ROUTE:
            continue
        m = e.metadata
        keys = {k: m[k] for k in ("category", "write", "dynamic_query", "query_preview", "kind", "module", "params") if k in m}
        lines.append(f"- {e.type} | {sanitize_inline(e.name, 80)} | {_loc(e)} | {sanitize_inline(str(keys), 200)}")
    sections.append("\n".join(lines))

    top_ids = {e.id for e in ranked[:300]}
    lines = ["# Call graph among the entities above (caller -> callee)"]
    for edge in graph.edges:
        if edge.source in top_ids and edge.target in top_ids:
            lines.append(f"- {sanitize_inline(graph.entities[edge.source].name, 70)} -[{edge.type}]-> {sanitize_inline(graph.entities[edge.target].name, 70)}")
            if len(lines) > 400:
                break
    sections.append("\n".join(lines))

    out, used = [], 0
    for s in sections:
        if used + len(s) > budget:
            out.append(s[: max(0, budget - used)] + "\n[... truncated to fit the context budget]")
            break
        out.append(s)
        used += len(s) + 2
    return "\n\n".join(out)
