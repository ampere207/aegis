import shutil

from app.intelligence.embeddings import HashingEmbedder
from app.intelligence.llm import set_llm_override
from app.intelligence.pipeline import AnalysisPipeline, MemorySnapshotStore


async def test_pipeline_end_to_end_and_incremental(tmp_path, fixture_repo, fake_llm):
    repo = tmp_path / "repo"
    shutil.copytree(fixture_repo, repo)
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "dep.js").write_text("eval('x')")  # vendored code is skipped
    store = MemorySnapshotStore()
    events = []

    async def progress(stage, msg, pct):
        events.append((stage, pct))

    llm = fake_llm('[{"title": "Admin plane shares DB layer with public API", "description": "save_user is reachable from both", "severity": "high", "type": "privilege_propagation"}]')
    set_llm_override(llm)
    try:
        result = await AnalysisPipeline(1, str(repo), repo_name="acme/sample", progress=progress, snapshot_store=store).run()
    finally:
        set_llm_override(None)

    stages = [s for s, _ in events]
    assert stages[:2] == ["parsing", "parsing"] and "graph" in stages and "rules" in stages and "reasoning" in stages
    assert [p for _, p in events] == sorted(p for _, p in events)
    s = result.summary
    assert s["files_parsed"] == 4 and s["files_reused"] == 0 and not s["incremental"]
    assert s["unauthenticated_routes"] >= 4 and s["llm_findings"] == 1
    assert any(p["severity"] == "critical" for p in s["attack_paths"])
    assert any(f["source"] == "llm" for f in result.findings)
    assert not any("node_modules" in (f.get("file_path") or "") for f in result.findings)
    # The LLM received graph context, not raw source, wrapped as untrusted data
    prompt = llm.calls[0][1].content
    assert "<untrusted_repository_data>" in prompt and "POST /exec" in prompt

    # Second run: nothing changed -> everything reused from snapshots
    (repo / "api" / "server.py").write_text((repo / "api" / "server.py").read_text() + "\n\ndef extra():\n    pass\n")
    again = await AnalysisPipeline(1, str(repo), snapshot_store=store).run()
    assert again.summary["files_reused"] == 3 and again.summary["files_parsed"] == 1 and again.summary["incremental"]
    assert len([f for f in again.findings if f["type"] == "attack_path"]) == len([f for f in result.findings if f["type"] == "attack_path"])


async def test_hashing_embedder_is_deterministic_and_semantic():
    emb = HashingEmbedder()
    a, b, c = await emb.embed(["execute sql query in database", "run database query", "render user avatar image"])
    dot = lambda x, y: sum(i * j for i, j in zip(x, y))
    assert len(a) == 384 and abs(dot(a, a) - 1) < 1e-6
    assert dot(a, b) > dot(a, c)
    assert (await emb.embed(["execute sql query in database"]))[0] == a
