"""API, security and worker integration tests (SQLite by default, PostgreSQL with TEST_DATABASE_URL)."""
import shutil
import uuid
from datetime import datetime, timedelta

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.config import settings
from app.core.db import session_scope
from app.models import Analysis, AnalysisStatus, AnalysisType, Repository, User
from app.services.github_tokens import store_user_token
from app.utils.security import create_session_token

CSRF = {"X-Requested-With": "aegis"}


@pytest.fixture(scope="module")
def client():
    from app.main import app

    with TestClient(app, base_url="http://testserver") as c:
        yield c


def call(client, fn, *args):
    return client.portal.call(fn, *args)


async def _make_user(login: str):
    async with session_scope() as s:
        user = User(github_id=str(uuid.uuid4().int)[:12], login=login, name=login.title())
        s.add(user)
        await s.flush()
        await store_user_token(s, user.id, f"gho_token_for_{login}", "repo", "bearer")
        await s.commit()
        return user.id


async def _make_repo(user_id: int, full_name: str):
    owner, name = full_name.split("/")
    async with session_scope() as s:
        repo = Repository(user_id=user_id, full_name=full_name, owner=owner, name=name, html_url=f"https://github.com/{full_name}", default_branch="main")
        s.add(repo)
        await s.commit()
        return repo.id


def auth_headers(user_id: int, sv: int = 0, extra: dict | None = None) -> dict:
    h = {"Cookie": f"aegis_session={create_session_token({'user_id': user_id, 'sv': sv})}"}
    return {**h, **(extra or {})}


@pytest.fixture(scope="module")
def users(client):
    alice = call(client, _make_user, "alice")
    bob = call(client, _make_user, "bob")
    repo = call(client, _make_repo, alice, f"alice/sample-{uuid.uuid4().hex[:6]}")
    return {"alice": alice, "bob": bob, "repo": repo}


# ------------------------------------------------------------------ auth
def test_me_and_unauthenticated_access(client, users):
    assert client.get("/api/auth/me").json() == {"authenticated": False}
    me = client.get("/api/auth/me", headers=auth_headers(users["alice"])).json()
    assert me["authenticated"] and me["user"]["login"] == "alice"
    assert client.get("/api/repos/imported").status_code == 401
    assert client.get(f"/api/repos/{users['repo']}/attack-paths").status_code == 401
    assert client.get(f"/api/repos/{users['repo']}/blast-radius/x").status_code == 401


def test_idor_other_users_repository_is_invisible(client, users):
    repo, bob = users["repo"], users["bob"]
    for path in ("", "/status", "/graph", "/attack-paths", "/findings", "/files", "/blast-radius/abc", "/analysis"):
        r = client.get(f"/api/repos/{repo}{path}", headers=auth_headers(bob))
        assert r.status_code == 404, path
    assert client.post(f"/api/repos/{repo}/analyze", headers=auth_headers(bob, extra=CSRF)).status_code == 404
    assert client.delete(f"/api/repos/{repo}", headers=auth_headers(bob, extra=CSRF)).status_code == 404
    assert client.get("/api/repos/imported", headers=auth_headers(bob)).json() == []


def test_csrf_protection_on_state_changing_requests(client, users):
    repo, alice = users["repo"], users["alice"]
    assert client.post(f"/api/repos/{repo}/analyze", headers=auth_headers(alice)).status_code == 403
    evil = auth_headers(alice, extra={**CSRF, "Origin": "https://evil.example"})
    assert client.post(f"/api/repos/{repo}/analyze", headers=evil).status_code == 403


def test_trusted_host(client):
    assert client.get("/health", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/health").json()["status"] == "ok"


def test_oauth_login_sets_state_and_callback_rejects_mismatch(client, monkeypatch):
    monkeypatch.setattr(settings, "GITHUB_CLIENT_ID", "client-123")
    r = client.get("/api/auth/login", follow_redirects=False)
    assert r.status_code == 302
    assert "state=" in r.headers["location"] and "redirect_uri=http%3A%2F%2Flocalhost%3A8000%2Fapi%2Fauth%2Fcallback" in r.headers["location"]
    assert "aegis_oauth_state=" in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]
    bad = client.get("/api/auth/callback?code=x&state=forged", headers={"Cookie": "aegis_oauth_state=real"}, follow_redirects=False)
    assert bad.status_code == 302 and "auth_error=invalid_oauth_state" in bad.headers["location"]
    missing = client.get("/api/auth/callback?code=x&state=a", follow_redirects=False)
    assert "auth_error=invalid_oauth_state" in missing.headers["location"]


def test_logout_revokes_existing_sessions(client):
    uid = call(client, _make_user, "carol")
    headers = auth_headers(uid)
    assert client.get("/api/auth/me", headers=headers).json()["authenticated"]
    assert client.post("/api/auth/logout", headers={**headers, **CSRF}).status_code == 200
    assert client.get("/api/auth/me", headers=headers).json() == {"authenticated": False}
    assert client.get("/api/repos/imported", headers=headers).status_code == 401


def test_import_rejects_invalid_names(client, users):
    r = client.post("/api/repos/import", json={"full_name": "../../etc"}, headers=auth_headers(users["alice"], extra=CSRF))
    assert r.status_code == 400


def test_import_uses_github_metadata_not_client_input(client, users, monkeypatch):
    from app.services.github_client import GitHubClient

    async def fake_get_repository(self, owner, name, token):
        assert token == "gho_token_for_bob"  # decrypted server-side
        return {"id": 99, "owner": owner, "name": name, "full_name": f"{owner}/{name}", "html_url": f"https://github.com/{owner}/{name}",
                "description": "real", "visibility": "private", "default_branch": "develop", "size_kb": 10}

    monkeypatch.setattr(GitHubClient, "get_repository", fake_get_repository)
    payload = {"full_name": "bob/project", "html_url": "file:///etc/passwd", "description": "spoofed"}
    r = client.post("/api/repos/import", json=payload, headers=auth_headers(users["bob"], extra=CSRF))
    assert r.status_code == 200, r.text
    body = r.json()
    again = client.post("/api/repos/import", json=payload, headers=auth_headers(users["bob"], extra=CSRF)).json()
    assert again["repo_id"] == body["repo_id"] and again["analysis_id"] == body["analysis_id"]  # deduplicated
    detail = client.get(f"/api/repos/{body['repo_id']}", headers=auth_headers(users["bob"])).json()
    assert detail["html_url"] == "https://github.com/bob/project" and detail["default_branch"] == "develop"
    assert detail["analyses"][0]["status"] == "pending"


# ------------------------------------------------------------- websocket
def test_websocket_requires_owner(client, users):
    repo = users["repo"]
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/api/ws/analysis/{repo}") as ws:
            ws.receive_text()
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/api/ws/analysis/{repo}", headers=auth_headers(users["bob"])) as ws:
            ws.receive_text()
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/api/ws/analysis/{repo}", headers=auth_headers(users["alice"], extra={"Origin": "https://evil.example"})) as ws:
            ws.receive_text()


# ---------------------------------------------------------- worker + API
async def _run_next_job():
    from app.worker import JobRunner, claim_next_job

    job_id = await claim_next_job()
    assert job_id is not None
    await JobRunner(job_id).run()
    return job_id


def test_full_analysis_job_end_to_end(client, users, monkeypatch, fixture_repo):
    alice, repo = users["alice"], users["repo"]
    import app.worker as worker_mod
    from app.services.git_service import workspace_path

    async def fake_sync(repo_id, full_name, branch, token):
        assert token == "gho_token_for_alice"
        dest = workspace_path(repo_id)
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(fixture_repo, dest)
        return "deadbeefcafe"

    monkeypatch.setattr(worker_mod, "sync_repository", fake_sync)
    h = auth_headers(alice)

    # Clear any pending jobs left by other tests so ours is next in the queue.
    async def _drain():
        from sqlalchemy import update
        async with session_scope() as s:
            await s.execute(update(Analysis).where(Analysis.status == AnalysisStatus.PENDING).values(status=AnalysisStatus.FAILED))
            await s.commit()
    call(client, _drain)

    with client.websocket_connect(f"/api/ws/analysis/{repo}", headers=h) as ws:
        r = client.post(f"/api/repos/{repo}/analyze", headers={**h, **CSRF})
        assert r.status_code == 200
        analysis_id = r.json()["analysis_id"]
        # dedupe while pending
        assert client.post(f"/api/repos/{repo}/analyze", headers={**h, **CSRF}).json()["analysis_id"] == analysis_id
        assert ws.receive_json()["stage"] == "queued"
        assert call(client, _run_next_job) == analysis_id
        stages = []
        while True:
            msg = ws.receive_json()
            stages.append(msg["stage"])
            if msg["stage"] in ("completed", "failed"):
                break
    assert stages[-1] == "completed", stages
    assert {"started", "cloning", "parsing", "graph", "rules"} <= set(stages)
    assert any(f["severity"] == "critical" for f in msg["findings"])

    detail = client.get(f"/api/repos/{repo}/analyses/{analysis_id}", headers=h).json()
    assert detail["status"] == "completed" and detail["started_at"] and detail["completed_at"] and detail["head_sha"] == "deadbeefcafe"
    assert detail["summary"]["files_parsed"] == 4
    assert detail["finding_counts"]["critical"] >= 2

    findings = client.get(f"/api/repos/{repo}/findings", headers=h).json()
    assert findings["analysis"]["id"] == analysis_id
    assert findings["findings"][0]["severity"] == "critical"

    imported = client.get("/api/repos/imported", headers=h).json()
    mine = next(r for r in imported if r["id"] == repo)
    assert mine["latest_analysis"]["status"] == "completed"

    graph = client.get(f"/api/repos/{repo}/graph", headers=h).json()
    assert graph["nodes"] and graph["edges"]
    route = next(n for n in graph["nodes"] if n["label"] == "POST /exec")
    blast = client.get(f"/api/repos/{repo}/blast-radius/{route['id']}", headers=h).json()
    assert "subprocess.run" in {n["label"] for n in blast["affected_nodes"]}
    upstream = client.get(f"/api/repos/{repo}/blast-radius/{route['id']}?direction=upstream", headers=h).json()
    assert upstream["affected_nodes"] == []
    assert client.get(f"/api/repos/{repo}/blast-radius/{route['id']}?depth=99", headers=h).status_code == 422

    paths = client.get(f"/api/repos/{repo}/attack-paths", headers=h).json()["paths"]
    assert any(p["source"]["name"] == "POST /exec" and p["severity"] == "critical" for p in paths)

    files = client.get(f"/api/repos/{repo}/files", headers=h).json()
    assert {f["path"] for f in files} == {"api/server.py", "web/server.js", "web/app/api/users/route.ts", "svc/main.go"}
    f = client.get(f"/api/repos/{repo}/file", params={"path": "api/server.py"}, headers=h).json()
    assert "subprocess" in f["content"] and f["entities"]
    assert client.get(f"/api/repos/{repo}/file", params={"path": "../../../etc/passwd"}, headers=h).status_code == 404

    search = client.get(f"/api/repos/{repo}/search", params={"q": "run shell command"}, headers=h)
    if settings.QDRANT_URL:
        assert search.status_code == 200 and search.json()["results"]
    else:
        assert search.status_code == 503

    # Re-analysis is incremental
    client.post(f"/api/repos/{repo}/analyze", headers={**h, **CSRF})
    second = call(client, _run_next_job)
    d2 = client.get(f"/api/repos/{repo}/analyses/{second}", headers=h).json()
    assert d2["analysis_type"] == AnalysisType.INCREMENTAL and d2["summary"]["files_reused"] == 4


def test_failed_job_records_error(client, users, monkeypatch):
    import app.worker as worker_mod
    from app.services.git_service import GitSyncError

    async def failing_sync(*a):
        raise GitSyncError("repository not found")

    monkeypatch.setattr(worker_mod, "sync_repository", failing_sync)
    h = auth_headers(users["alice"])
    aid = client.post(f"/api/repos/{users['repo']}/analyze", headers={**h, **CSRF}).json()["analysis_id"]
    call(client, _run_next_job)
    d = client.get(f"/api/repos/{users['repo']}/analyses/{aid}", headers=h).json()
    assert d["status"] == "failed" and "repository not found" in d["error_message"]


async def _stale_jobs(repo_id):
    from app.worker import recover_stale_jobs

    old = datetime.utcnow() - timedelta(hours=1)
    async with session_scope() as s:
        a = Analysis(repository_id=repo_id, status=AnalysisStatus.RUNNING, analysis_type="FULL", attempts=1, heartbeat_at=old)
        b = Analysis(repository_id=repo_id, status=AnalysisStatus.RUNNING, analysis_type="FULL", attempts=settings.JOB_MAX_ATTEMPTS, heartbeat_at=old)
        s.add_all([a, b])
        await s.commit()
        ids = (a.id, b.id)
    await recover_stale_jobs()
    async with session_scope() as s:
        return [(await s.get(Analysis, i)).status for i in ids]


def test_stale_jobs_are_requeued_or_failed(client, users):
    requeued, failed = call(client, _stale_jobs, users["repo"])
    assert requeued == AnalysisStatus.PENDING and failed == AnalysisStatus.FAILED
    # leave the queue clean
    async def _cleanup():
        from sqlalchemy import update
        async with session_scope() as s:
            await s.execute(update(Analysis).where(Analysis.status == AnalysisStatus.PENDING).values(status=AnalysisStatus.FAILED))
            await s.commit()
    call(client, _cleanup)


def test_pr_comment_requires_completed_review(client, users):
    r = client.post(f"/api/repos/{users['repo']}/pr/3/comment", json={}, headers=auth_headers(users["alice"], extra=CSRF))
    assert r.status_code == 404


def test_delete_repository(client, users):
    rid = call(client, _make_repo, users["alice"], "alice/throwaway")
    h = auth_headers(users["alice"], extra=CSRF)
    assert client.delete(f"/api/repos/{rid}", headers=h).status_code == 200
    assert client.get(f"/api/repos/{rid}", headers=h).status_code == 404
