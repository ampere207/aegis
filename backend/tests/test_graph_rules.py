from app.intelligence.analysis.rules import compute_attack_paths, run_rules
from app.intelligence.graph.model import build_security_graph
from app.intelligence.parser.engine import EntityType, ParserEngine
from app.intelligence.parser.extractors import build_extractors
from app.intelligence.pipeline import iter_source_files


def graph_for(root):
    engine = ParserEngine()
    ex = build_extractors(engine)
    results = {}
    for abs_path, rel in iter_source_files(str(root)):
        lang = engine.language_for_path(rel)
        if lang:
            results[rel] = ex[lang].extract(rel, engine.parse_file(abs_path))
    return build_security_graph(results)


def test_attack_paths(fixture_repo):
    g = graph_for(fixture_repo)
    paths = compute_attack_paths(g)
    by_pair = {(p["source"]["name"], p["sink"]["name"]): p for p in paths}
    exec_path = by_pair[("POST /exec", "subprocess.run")]
    assert exec_path["severity"] == "critical" and not exec_path["authenticated"]
    assert [n["name"] for n in exec_path["path"]] == ["POST /exec", "execute", "run_cmd", "subprocess.run"]
    assert by_pair[("ANY /run", "exec.Command")]["severity"] == "critical"
    assert by_pair[("GET /search", "db.query")]["severity"] == "high"
    # Authenticated routes are not reported as public attack paths
    assert by_pair[("POST /admin/report", "exec")]["authenticated"] is True


def test_no_false_edge_from_method_call_to_same_named_function(fixture_repo):
    """`cursor.execute(...)` must not resolve to the route handler named `execute`."""
    g = graph_for(fixture_repo)
    load_user = next(e for e in g.entities.values() if e.name == "load_user")
    targets = {g.entities[t].name for t in g.successors(load_user.id)}
    assert "execute" not in targets


def test_rule_findings(fixture_repo):
    g = graph_for(fixture_repo)
    findings = run_rules(g)
    titles = {f["title"]: f for f in findings}
    assert titles["Unauthenticated `POST /exec` reaches command execution"]["severity"] == "critical"
    assert titles["Unauthenticated `ANY /run` reaches command execution"]["severity"] == "critical"
    injections = [f for f in findings if f["type"] == "injection"]
    assert {f["file_path"] for f in injections} == {"api/server.py", "web/server.js", "svc/main.go"}
    assert any(f["type"] == "privilege_propagation" and "db.execute" in f["title"] for f in findings)
    assert any(f["type"] == "secret" for f in findings)
    assert any(f["type"] == "tls_verification_disabled" for f in findings)
    assert all(f["source"] == "rules" and f["fingerprint"] for f in findings)
    severities = [f["severity"] for f in findings]
    order = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}
    assert severities == sorted(severities, key=lambda s: -order[s])


def test_neighborhood_and_reachability(fixture_repo):
    g = graph_for(fixture_repo)
    route = next(e for e in g.of_type(EntityType.API_ROUTE) if e.name == "POST /exec")
    reach = g.reachable(route.id)
    assert any(g.entities[i].name == "subprocess.run" for i in reach)
    assert route.id in g.neighborhood([route.id])
