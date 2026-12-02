"""Deterministic, graph-based security rules.

These run without any LLM and produce reproducible findings: attack paths from unauthenticated
entry points to dangerous sinks, injection-prone queries reachable from requests, inconsistent access
control, hardcoded secrets and misused security primitives.
"""
import hashlib
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from ..graph.model import SecurityGraph
from ..parser.engine import EntityType, SemanticEntity

SEVERITY_ORDER = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}

SENSITIVE_SEVERITY = {
    "command_execution": "critical",
    "code_execution": "critical",
    "insecure_deserialization": "high",
    "template_injection": "high",
    "filesystem_mutation": "medium",
    "deserialization": "low",
}

ISSUE_TEXT = {
    "weak_hash": ("Weak hash algorithm", "MD5/SHA-1 are collision-prone and unsuitable for security purposes.",
                  "Use SHA-256 or better for integrity, and a password hash (bcrypt/argon2/scrypt) for credentials."),
    "weak_cipher": ("Weak or broken cipher", "DES/RC4/ECB-mode encryption does not provide confidentiality against modern attackers.",
                    "Use an authenticated cipher such as AES-GCM or ChaCha20-Poly1305."),
    "jwt_verification_disabled": ("JWT decoded without signature verification", "Tokens decoded without verification can be forged by any client.",
                                  "Always verify the signature and pin the expected algorithms when decoding JWTs."),
    "tls_verification_disabled": ("TLS certificate verification disabled", "Disabling certificate verification enables man-in-the-middle attacks on outbound connections.",
                                  "Remove verify=False / rejectUnauthorized:false / InsecureSkipVerify and trust the correct CA bundle instead."),
    "xss_sink": ("Raw HTML sink", "Writing unescaped HTML into the page is a cross-site scripting sink if any input reaches it.",
                 "Render text through the framework's escaping, or sanitize with a vetted library before inserting HTML."),
}


def max_severity(*sevs: str) -> str:
    return max(sevs, key=lambda s: SEVERITY_ORDER.get(s, 0)) if sevs else "info"


def _fingerprint(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:20]


def _brief(e: SemanticEntity) -> Dict[str, Any]:
    return {"id": e.id, "name": e.name, "type": e.type, "file_path": e.file_path, "line_start": e.line_start}


def sink_severity(sink: SemanticEntity, authenticated: bool) -> Tuple[str, str]:
    """Return (severity, short label) for a route reaching `sink`."""
    meta = sink.metadata
    if sink.type == EntityType.SENSITIVE_OPERATION:
        sev = SENSITIVE_SEVERITY.get(meta.get("category", ""), "medium")
        label = meta.get("category", "sensitive operation").replace("_", " ")
        if authenticated:
            sev = {"critical": "medium", "high": "medium"}.get(sev, "low")
        return sev, label
    if sink.type == EntityType.DATABASE_OPERATION:
        if meta.get("dynamic_query"):
            return ("high", "dynamically built query")
        if authenticated:
            return ("info", "database access")
        return ("high", "database write") if meta.get("write") else ("medium", "database read")
    return ("low", sink.type)


def compute_attack_paths(graph: SecurityGraph, max_depth: int = 12) -> List[Dict[str, Any]]:
    """Every (route -> sink) pair reachable over CALLS edges, with the shortest path found by BFS."""
    paths: List[Dict[str, Any]] = []
    sinks = {e.id for e in graph.of_type(*EntityType.SINKS)}
    for route in graph.of_type(EntityType.API_ROUTE):
        authenticated = bool(route.metadata.get("auth_required"))
        parents = graph.reachable(route.id, max_depth)
        for sink_id in sinks & parents.keys():
            sink = graph.entities[sink_id]
            severity, label = sink_severity(sink, authenticated)
            node_ids = graph.path_to(parents, sink_id)
            paths.append({
                "source": _brief(route),
                "sink": _brief(sink),
                "authenticated": authenticated,
                "severity": severity,
                "label": label,
                "category": sink.metadata.get("category"),
                "path": [_brief(graph.entities[n]) for n in node_ids],
            })
    paths.sort(key=lambda p: (-SEVERITY_ORDER[p["severity"]], len(p["path"])))
    return paths


def run_rules(graph: SecurityGraph, attack_paths: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    attack_paths = compute_attack_paths(graph) if attack_paths is None else attack_paths
    findings: List[Dict[str, Any]] = []

    # 1. Unauthenticated entry points reaching dangerous sinks (grouped per route).
    by_route: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for p in attack_paths:
        if not p["authenticated"] and SEVERITY_ORDER[p["severity"]] >= SEVERITY_ORDER["medium"]:
            by_route[p["source"]["id"]].append(p)
    for route_id, plist in by_route.items():
        route = graph.entities[route_id]
        severity = max_severity(*(p["severity"] for p in plist))
        worst = max(plist, key=lambda p: SEVERITY_ORDER[p["severity"]])
        sinks_desc = "; ".join(sorted({f"{p['label']} via `{p['sink']['name']}` ({p['sink']['file_path']}:{p['sink']['line_start']})" for p in plist}))[:900]
        chain = " → ".join(n["name"] for n in worst["path"])
        findings.append({
            "title": f"Unauthenticated `{route.name}` reaches {worst['label']}",
            "description": (
                f"The route `{route.name}` ({route.file_path}:{route.line_start}) has no detected authentication "
                f"({route.metadata.get('auth_evidence', 'no auth check')}) yet its call graph reaches: {sinks_desc}. "
                f"Shortest chain: {chain}."
            ),
            "severity": severity,
            "type": "attack_path",
            "file_path": route.file_path,
            "line_start": route.line_start,
            "recommendation": "Require authentication/authorization on this route (or the shared handler), and validate input before it reaches the sink.",
            "fingerprint": _fingerprint("attack_path", route.id),
            "metadata": {"entity_ids": [route_id] + [p["sink"]["id"] for p in plist], "path": [n["id"] for n in worst["path"]]},
        })

    # 2. Injection: dynamically built queries / commands reachable from any route.
    reach_from: Dict[str, List[str]] = defaultdict(list)
    for p in attack_paths:
        reach_from[p["sink"]["id"]].append(p["source"]["name"])
    for sink in graph.of_type(EntityType.DATABASE_OPERATION):
        if not sink.metadata.get("dynamic_query"):
            continue
        routes = sorted(set(reach_from.get(sink.id, [])))
        severity = "high" if routes else "medium"
        reach = f"Reachable from {', '.join(routes[:5])}." if routes else "No HTTP route was found that reaches it, but any caller passing untrusted input is affected."
        findings.append({
            "title": f"Possible SQL/NoSQL injection in `{sink.name}`",
            "description": f"The query at {sink.file_path}:{sink.line_start} is built with string interpolation or concatenation. {reach}",
            "severity": severity,
            "type": "injection",
            "file_path": sink.file_path,
            "line_start": sink.line_start,
            "recommendation": "Use parameterized queries / bound parameters instead of building query strings from variables.",
            "fingerprint": _fingerprint("injection", sink.id),
            "metadata": {"entity_ids": [sink.id], "routes": routes},
        })

    # 3. Inconsistent access control: one sink reachable from both public and protected routes.
    auth_state: Dict[str, Dict[bool, List[str]]] = defaultdict(lambda: {True: [], False: []})
    for p in attack_paths:
        sink = graph.entities[p["sink"]["id"]]
        if sink.type == EntityType.SENSITIVE_OPERATION or sink.metadata.get("write"):
            auth_state[sink.id][p["authenticated"]].append(p["source"]["name"])
    for sink_id, state in auth_state.items():
        if state[True] and state[False]:
            sink = graph.entities[sink_id]
            findings.append({
                "title": f"Inconsistent access control around `{sink.name}`",
                "description": (
                    f"`{sink.name}` ({sink.file_path}:{sink.line_start}) is reachable from authenticated routes "
                    f"({', '.join(sorted(set(state[True]))[:4])}) and from unauthenticated ones ({', '.join(sorted(set(state[False]))[:4])}). "
                    "Protection is applied at some entry points but not others, so the check can be bypassed."
                ),
                "severity": "high",
                "type": "privilege_propagation",
                "file_path": sink.file_path,
                "line_start": sink.line_start,
                "recommendation": "Enforce authorization at the shared function or data layer instead of relying on each route.",
                "fingerprint": _fingerprint("inconsistent_auth", sink_id),
                "metadata": {"entity_ids": [sink_id]},
            })

    # 4. Unauthenticated outbound requests (SSRF surface).
    for route in graph.of_type(EntityType.API_ROUTE):
        if route.metadata.get("auth_required"):
            continue
        parents = graph.reachable(route.id)
        outbound = [graph.entities[i] for i in parents if graph.entities.get(i) and graph.entities[i].type == EntityType.SERVICE_CALL]
        if outbound:
            findings.append({
                "title": f"Unauthenticated `{route.name}` triggers outbound requests",
                "description": f"`{route.name}` can make server-side HTTP calls ({', '.join(sorted({o.name for o in outbound})[:4])}). If any URL component comes from the request this is an SSRF vector.",
                "severity": "low",
                "type": "ssrf_surface",
                "file_path": route.file_path,
                "line_start": route.line_start,
                "recommendation": "Never build outbound URLs from request input without an allow-list; block internal address ranges.",
                "fingerprint": _fingerprint("ssrf", route.id),
                "metadata": {"entity_ids": [route.id] + [o.id for o in outbound]},
            })

    # 5. Hardcoded secrets.
    for secret in graph.of_type(EntityType.SECRET):
        kind = secret.metadata.get("kind", "hardcoded_credential")
        findings.append({
            "title": f"Hardcoded secret `{secret.name}`",
            "description": f"A {kind.replace('_', ' ')} appears to be committed at {secret.file_path}:{secret.line_start} (value {secret.metadata.get('preview', 'redacted')}).",
            "severity": secret.metadata.get("severity_hint", "high"),
            "type": "secret",
            "file_path": secret.file_path,
            "line_start": secret.line_start,
            "recommendation": "Rotate the credential, remove it from the repository history, and load it from a secret manager or environment variable.",
            "fingerprint": _fingerprint("secret", secret.file_path, secret.name, str(secret.line_start)),
            "metadata": {"entity_ids": [secret.id]},
        })

    # 6. Misused security primitives.
    for issue in graph.of_type(EntityType.SECURITY_ISSUE):
        cat = issue.metadata.get("category", "")
        title, desc, rec = ISSUE_TEXT.get(cat, ("Security weakness", "A risky security pattern was detected.", "Review this usage."))
        findings.append({
            "title": f"{title}: `{issue.name}`",
            "description": f"{desc} Found at {issue.file_path}:{issue.line_start}.",
            "severity": issue.metadata.get("severity_hint", "medium"),
            "type": cat or "security_issue",
            "file_path": issue.file_path,
            "line_start": issue.line_start,
            "recommendation": rec,
            "fingerprint": _fingerprint("issue", issue.id),
            "metadata": {"entity_ids": [issue.id]},
        })

    for f in findings:
        f["source"] = "rules"
    findings.sort(key=lambda f: -SEVERITY_ORDER.get(f["severity"], 0))
    return findings


def risk_score(entity: SemanticEntity, graph: SecurityGraph) -> int:
    """Rough priority used to decide what goes into the LLM's limited context window."""
    m = entity.metadata
    score = {
        EntityType.API_ROUTE: 5, EntityType.SENSITIVE_OPERATION: 6, EntityType.DATABASE_OPERATION: 4,
        EntityType.SECRET: 5, EntityType.SECURITY_ISSUE: 4, EntityType.SERVICE_CALL: 3,
        EntityType.SECURITY_CONTROL: 2, EntityType.FUNCTION: 1, EntityType.CLASS: 1,
    }.get(entity.type, 0)
    if entity.type == EntityType.API_ROUTE and not m.get("auth_required"):
        score += 3
    if m.get("dynamic_query"):
        score += 4
    if m.get("write"):
        score += 1
    if entity.type == EntityType.FUNCTION:
        score += min(3, len(graph.successors(entity.id)))
    return score
