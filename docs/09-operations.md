# 9. Operations: Configure, Run, Test, Troubleshoot

## Configuration

All backend settings are environment variables, read by `backend/app/core/config.py` (pydantic-settings). Docker Compose reads them from **`docker/.env`**; copy `.env.example` there.

| Variable | Default | Purpose |
|---|---|---|
| `APP_ENV` | `development` | `production` requires a strong `SECRET_KEY`, forbids `*` in `ALLOWED_HOSTS`, and enables secure cookies and HSTS |
| `SECRET_KEY` | — | Signs session JWTs and derives the token-encryption key. Generate with `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `TOKEN_ENCRYPTION_KEY` | derived | Optional dedicated Fernet key |
| `DATABASE_URL` | **required** | `postgresql+asyncpg://user:pass@host:5432/db` |
| `REDIS_URL` | `redis://localhost:6379/0` | Cache and events (optional) |
| `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` | — | Graph database (optional) |
| `QDRANT_URL` | — | Vector index (optional) |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | — | GitHub OAuth app |
| `OAUTH_REDIRECT_URI` | `{BACKEND_ORIGIN}/api/auth/callback` | Must match the OAuth app's callback URL |
| `GEMINI_API_KEY` | — | Enables AI reasoning and Gemini embeddings |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Reasoning model |
| `GEMINI_EMBEDDING_MODEL` | `models/text-embedding-004` | Embedding model |
| `LLM_CONTEXT_CHARS`, `LLM_MAX_RETRIES` | `60000`, `1` | LLM context budget and corrective retries |
| `FRONTEND_ORIGIN`, `BACKEND_ORIGIN` | `http://localhost:3000`, `http://localhost:8000` | CORS, Origin checks, redirects |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1,backend,0.0.0.0` | Accepted `Host` headers |
| `COOKIE_SECURE` | auto | Force the cookie `Secure` flag on or off |
| `SESSION_TTL_SECONDS` | 7 days | Session lifetime |
| `REPOS_STORAGE_PATH` | `/repos_storage` | Where workspaces are cloned |
| `MAX_REPO_SIZE_MB`, `MAX_FILE_BYTES`, `MAX_FILES`, `CLONE_TIMEOUT_SECONDS` | 500, 512 KB, 5000, 300 | Ingestion limits |
| `EMBEDDED_WORKER` | `true` | Run a worker inside the API process |
| `WORKER_CONCURRENCY`, `WORKER_POLL_SECONDS` | 1, 2 | Worker parallelism and polling interval |
| `JOB_MAX_ATTEMPTS`, `JOB_STALE_SECONDS` | 3, 180 | Crash-recovery policy |

Frontend: `NEXT_PUBLIC_API_URL` / `NEXT_PUBLIC_WS_URL` (WebSocket target), `BACKEND_INTERNAL_URL` (where `/api` is proxied).

## Running with Docker (recommended)

```bash
cp .env.example docker/.env      # then fill SECRET_KEY, GITHUB_CLIENT_ID/SECRET, optionally GEMINI_API_KEY
./scripts/start-dev.sh            # = docker compose -f docker/docker-compose.yml up --build
```

The Compose stack starts, in dependency order:

1. `postgres`, `redis`, `neo4j` (each with a healthcheck) and `qdrant`, with named volumes so data survives restarts;
2. `backend`, once the datastores are healthy (`EMBEDDED_WORKER=false`), with its own healthcheck on `/health`;
3. `worker` (`python -m app.worker`), once the backend is healthy, so the schema already exists;
4. `frontend`.

Source folders are bind-mounted, so code changes reload automatically. Add workers with `docker compose -f docker/docker-compose.yml up --scale worker=3`.

The GitHub OAuth app's callback URL must be `http://localhost:8000/api/auth/callback`.

## Running without Docker

```bash
docker compose -f docker/docker-compose.yml up -d postgres redis neo4j qdrant
cd backend && poetry install && poetry run uvicorn app.main:app --reload --port 8000
cd frontend && npm install && BACKEND_INTERNAL_URL=http://localhost:8000 npm run dev
```

Put `localhost` addresses in `backend/.env`. The API runs an embedded worker by default; start more with `poetry run python -m app.worker`.

## Testing

```bash
cd backend && poetry run pytest
```

43 tests in `backend/tests/`:

| File | Covers |
|---|---|
| `test_extractors.py` | Routes, auth and sinks for FastAPI, Express, Next.js, Go and NestJS; per-function names; token formats; placeholders not flagged as secrets |
| `test_graph_rules.py` | Exact attack paths and severities, the false-edge regression (`cursor.execute`), every rule type |
| `test_diff.py` | Diff parser edge cases (`--- ` content lines, single-line hunks, add/delete/rename) |
| `test_llm.py` | JSON extraction variants, schema validation, retry-once behaviour, untrusted-data fencing |
| `test_pipeline.py` | Whole pipeline with a fake LLM, progress order, vendored code skipped, incremental reuse, local embeddings |
| `test_pr_analyzer.py` | Auth removal and a new attack path detected; old issues not repeated; PR text fenced |
| `test_security.py` | Token encryption and legacy plaintext, JWT forgery and expiry, name validation, git token handling, path traversal and symlinks |
| `test_api.py` | IDOR on every route, CSRF, trusted hosts, OAuth state, logout revocation, import uses GitHub metadata, WebSocket auth and origin, a full job end to end over a live WebSocket, failure recording, stale-job recovery, deletion |

The fixture `tests/fixtures/sample_repo/` is a small, **intentionally vulnerable** multi-language app; it's both the test input and a good demo of what Aegis detects.

By default tests use SQLite and skip external services. To run them against real ones:

```bash
TEST_DATABASE_URL=postgresql+asyncpg://aegis:aegis@localhost:5432/aegis \
TEST_REDIS_URL=redis://localhost:6379/0 \
TEST_NEO4J_URI=bolt://localhost:7687 TEST_NEO4J_PASSWORD=change-me \
TEST_QDRANT_URL=http://localhost:6333 \
poetry run pytest
```

The frontend is checked with `npx tsc --noEmit` and `npx next build`.

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| Landing page shows "Sign-in expired or was tampered with" | The `state` cookie was missing: the login and callback hosts differ, or cookies are blocked. Use `localhost` everywhere (not a mix of `127.0.0.1` and `localhost`). |
| "GitHub OAuth is not configured on the server" | `GITHUB_CLIENT_ID` isn't set in `docker/.env`. |
| `400 Invalid host header` | The hostname you use isn't in `ALLOWED_HOSTS`. |
| `403 Missing X-Requested-With header` | Calling the API by hand without the CSRF header: add `-H "X-Requested-With: aegis"`. |
| Scan stuck at `queued` | No worker running: check the `worker` service, or set `EMBEDDED_WORKER=true`. |
| Scan fails with "Could not fetch repository" | The token can't read the repo (sign in again), or the repo is larger than `MAX_REPO_SIZE_MB`. |
| "AI reasoning: off" | No `GEMINI_API_KEY`. Rules still run. |
| Search says unavailable | `QDRANT_URL` not set or Qdrant down. |
| Progress doesn't update live | WebSocket blocked: check `NEXT_PUBLIC_API_URL`/`NEXT_PUBLIC_WS_URL`, and that `FRONTEND_ORIGIN` matches the page URL exactly. |
| Graph empty but findings exist | Neo4j was down during the scan; the graph endpoint falls back to snapshots, so re-scan or check `/health`. |
| After changing `SECRET_KEY`, everyone is logged out and must sign in again | Expected: sessions and stored tokens were tied to the old key. |

`GET /health` reports which optional services are connected.

## Scaling and production

| Concern | Approach |
|---|---|
| More analyses at once | Add worker processes; `SKIP LOCKED` keeps claims exclusive |
| More users / WebSockets | Add API instances behind a load balancer; Redis pub/sub fans events out to all of them (no sticky sessions needed) |
| Large repositories | Incremental snapshots, size limits, CPU work in threads |
| LLM cost | One LLM call per scan or review (two on a retry), with a bounded context |
| Isolation | Run workers in an isolated, unprivileged sandbox (they process untrusted code) |
| Secrets | `APP_ENV=production`, a strong `SECRET_KEY`, a dedicated `TOKEN_ENCRYPTION_KEY`, TLS everywhere |

Next: [10. Interview guide](10-interview-guide.md)
