# 2. Architecture

This chapter explains every moving part, why it exists, and how a request travels through the system.

## Components

```mermaid
flowchart TB
    subgraph Client
        B[Browser]
    end
    subgraph App["Application processes"]
        FE["Next.js frontend :3000"]
        API["FastAPI API :8000"]
        W["Worker(s): python -m app.worker"]
    end
    subgraph Data["Stateful services"]
        PG[(PostgreSQL)]
        RD[(Redis)]
        N4[(Neo4j)]
        QD[(Qdrant)]
    end
    subgraph External
        GH[GitHub API + git over HTTPS]
        GM[Google Gemini]
    end

    B -->|pages, /api/* rewrite| FE
    FE -->|proxied /api/*| API
    B <-->|WebSocket /api/ws/...| API
    API --> PG
    API --> RD
    API --> N4
    API --> QD
    API --> GH
    W --> PG
    W --> RD
    W --> N4
    W --> QD
    W --> GH
    W --> GM
```

| Component | What it does | Code |
|---|---|---|
| **Frontend** (Next.js 15) | Renders the UI. Requests to `/api/*` are rewritten (proxied) to the backend, so the browser sees a single origin and the session cookie just works. | `frontend/` |
| **API** (FastAPI) | Authentication, ownership-checked REST endpoints, WebSockets. Queues analyses but does not run them, unless the embedded worker is on. | `backend/app/main.py`, `backend/app/api/` |
| **Worker** | Claims queued analyses from Postgres and runs them: clone, parse, graph, rules, embeddings, LLM, persist. | `backend/app/worker.py` |
| **PostgreSQL** | System of record: users, encrypted tokens, repositories, analyses (also the job queue), findings, PRs, file snapshots. | `backend/app/models/` |
| **Redis** | Response cache, and the pub/sub channel that carries progress events from workers to API instances. | `services/redis_client.py`, `core/cache.py`, `services/events.py` |
| **Neo4j** | The security knowledge graph, used for graph, blast-radius and attack-path queries. | `services/neo4j_service.py` |
| **Qdrant** | Vector index of entities for semantic search. | `services/qdrant_service.py` |
| **GitHub** | OAuth sign-in, listing repos and PRs, fetching diffs and file contents, posting PR comments, and git cloning. | `services/github_client.py`, `services/git_service.py` |
| **Gemini** | LLM reasoning and (optionally) embeddings. | `intelligence/llm.py`, `intelligence/embeddings.py` |

### API and worker: one code base, two roles

The API and the worker import the same Python package. The difference is only what they run:

- `EMBEDDED_WORKER=true` (default): the API process also runs a worker loop. One process, simplest for local development.
- Docker Compose sets `EMBEDDED_WORKER=false` on the API and runs a separate `worker` service. The API stays responsive, and you can run many workers (`docker compose up --scale worker=3`).

This works because the **job queue is in Postgres** and **progress events go through Redis**, so the API and workers never need to talk to each other directly. See [chapter 5](05-jobs-and-realtime.md).

## Why four datastores?

Each store does something the others do badly. Interviewers often ask about this.

| Store | Why it's the right tool | What would go wrong with another |
|---|---|---|
| **PostgreSQL** | Transactions, foreign keys, history. Its row locking (`FOR UPDATE SKIP LOCKED`) also makes it a reliable job queue without another broker. | Graph or vector stores aren't a good system of record for users and history. |
| **Neo4j** | Questions like "everything reachable within 6 hops" or "shortest path from any public route to any sink" are one line of Cypher: `MATCH p = shortestPath((a)-[:CALLS*1..12]->(b))`. | In SQL this needs recursive CTEs that get slow and hard to read as depth grows. |
| **Qdrant** | Approximate nearest-neighbour search over embedding vectors, filtered by repository. | Postgres can do vectors with extensions, but Qdrant is purpose-built and keeps the search index separate. |
| **Redis** | Expiring cache keys, and pub/sub fan-out so every API instance hears every progress event. | Postgres `LISTEN/NOTIFY` could work but is less suited to high-volume fan-out; in-memory events don't work across processes. |

**Neo4j, Qdrant and Redis are optional at runtime.** Without Neo4j, graph endpoints rebuild the graph from Postgres snapshots. Without Redis, events are delivered in-process only (fine with the embedded worker). Without Qdrant, semantic search is disabled. Only PostgreSQL is required.

## The analysis at a glance

```mermaid
flowchart LR
    A[Clone / fetch repo] --> B[Parse files with Tree-sitter]
    B --> C[Extract entities + call sites]
    C --> D[Build call graph]
    D --> E[(Neo4j)]
    D --> F[Rules engine: attack paths + findings]
    D --> G[Embeddings → Qdrant]
    F --> H[LLM reasoning over graph summary]
    F --> I[(Findings in Postgres)]
    H --> I
```

Two design choices to notice:

1. **The graph is built in Python first and then copied to Neo4j.** The rules engine analyses the in-memory graph, so findings never depend on Neo4j being up, and tests can run without it. Neo4j serves the interactive queries in the UI.
2. **The LLM sees a summary of the graph, not raw code.** A whole repository doesn't fit in a prompt, and structured input focuses the model on architecture. Details are in [chapter 3](03-analysis-engine.md).

## End-to-end flows

### Sign in

```mermaid
sequenceDiagram
    participant B as Browser
    participant API
    participant GH as GitHub
    B->>API: GET /api/auth/login
    API-->>B: redirect to GitHub + short-lived state cookie
    B->>GH: approve access
    GH-->>B: redirect to /api/auth/callback?code&state
    B->>API: callback
    API->>API: check state matches cookie
    API->>GH: exchange code for access token (server-side, uses client secret)
    API->>GH: read profile
    API->>API: upsert user, store token encrypted
    API-->>B: set session cookie, redirect to /dashboard
```

The browser never sees the GitHub token; it only holds a signed session cookie. Full details in [chapter 6](06-security.md).

### Import a repository

1. The import page lists your GitHub repos (`GET /api/repos/available`).
2. You click **Import**, and the frontend sends only `{"full_name": "owner/name"}` to `POST /api/repos/import`.
3. The API validates the name, **re-fetches the repo's real metadata from GitHub** with your token (so a client can't inject a fake clone URL), rejects repos over the size limit, and saves the repository row.
4. It **queues** a full analysis (an `analyses` row with status `PENDING`) and returns immediately.
5. A worker picks the job up within seconds; the browser follows along over the WebSocket.

### A full scan (inside the worker)

| Stage (shown in UI) | Progress | What happens |
|---|---|---|
| `queued` | 0% | Waiting for a worker |
| `started` | 5% | A worker claimed the job |
| `cloning` | 8% | `git clone` (first time) or `git fetch` + `reset` (re-scan), authenticated with your token |
| `parsing` | 15–35% | Walk the files; reuse snapshots of unchanged files; parse and extract the rest |
| `graph` | 45% | Build the call graph and replace this repo's graph in Neo4j |
| `rules` | 55% | Compute attack paths and deterministic findings |
| `indexing` | 65% | Embed entities and store them in Qdrant |
| `reasoning` | 75% | LLM review (skipped without a Gemini key) |
| `completed` | 100% | Findings saved, cache invalidated, final event with findings sent |

If any step raises an error, the job is marked `failed` with the error message, and a `failed` event is sent.

### Viewing results

The repo page loads data with plain REST calls (`/findings`, `/attack-paths`, `/graph`, `/files`, `/file`, `/search`) and keeps a WebSocket open for live events. When a `completed` event arrives, it reloads the data. Graph and blast-radius responses are cached in Redis and invalidated when a new analysis completes.

## Request lifecycle inside the API

Every HTTP request passes through:

1. **TrustedHostMiddleware:** rejects requests whose `Host` header isn't in `ALLOWED_HOSTS`.
2. **CORS middleware:** only the frontend origin may make credentialed cross-origin requests.
3. **Security middleware** (`main.py`): for `POST`/`PUT`/`PATCH`/`DELETE` on `/api/*`, requires the `X-Requested-With: aegis` header and rejects foreign `Origin` headers (CSRF protection). Adds security headers to every response.
4. **Route dependencies** (`api/deps.py`): `db_session` opens a database session; `current_user` reads and verifies the session cookie; `owned_repo` loads the repository and returns 404 unless it belongs to you.
5. **Handler:** does the work and returns JSON.

## Startup and shutdown

`services/lifecycle.py` is shared by the API and the standalone worker:

1. Validate settings (in production: a strong `SECRET_KEY` is required, and `*` isn't allowed in `ALLOWED_HOSTS`).
2. Connect to Postgres with retries and **upgrade the schema** (create missing tables, add missing columns; safe to run repeatedly, serialized with an advisory lock).
3. Connect to Redis, Neo4j and Qdrant. Failures are logged and the feature is disabled rather than crashing the app.
4. API only: start the Redis event listener, and the embedded worker if enabled.

Shutdown stops the worker and listener, then closes every connection.

## Directory map

```text
backend/app/
├── main.py                  FastAPI app, middleware, lifespan, /health
├── worker.py                Worker loop, JobRunner, stale-job recovery
├── api/
│   ├── deps.py              db_session, current_user, owned_repo
│   ├── auth.py              /login, /callback, /me, /logout
│   ├── repos.py             repositories, analyses, PRs, graph, code, search
│   ├── ws.py                WebSocket endpoint
│   └── store_token.py       store a personal access token
├── core/
│   ├── config.py            all settings (environment variables)
│   ├── db.py                async engine and sessions
│   ├── schema.py            create + upgrade schema (also used by Alembic)
│   └── cache.py             Redis cache helpers and invalidation
├── intelligence/
│   ├── parser/engine.py     Tree-sitter, SemanticEntity, EntityType
│   ├── parser/patterns.py   regexes: auth names, secrets, token formats
│   ├── parser/extractors/   python.py, typescript.py, go.py, base.py
│   ├── graph/model.py       SecurityGraph and build_security_graph()
│   ├── analysis/rules.py    attack paths, findings, risk scores
│   ├── context.py           LLM context builder
│   ├── llm.py               model access, untrusted-data wrapping, output validation
│   ├── reasoning/workflow.py LangGraph workflow
│   ├── embeddings.py        Gemini and local embedders
│   ├── pipeline.py          full scan orchestration + snapshot stores
│   └── pr_analyzer.py       PR graph-delta review
├── models/                  SQLAlchemy tables
├── schemas/                 Pydantic request/response models
├── services/
│   ├── git_service.py       hardened clone/fetch, safe file access
│   ├── github_client.py     GitHub REST calls
│   ├── github_tokens.py     encrypted token storage
│   ├── jobs.py              enqueue analyses
│   ├── events.py            WebSocket manager, Redis pub/sub relay
│   ├── lifecycle.py         startup/shutdown
│   ├── diff_service.py      unified diff parser
│   ├── neo4j_service.py     graph writes and queries
│   ├── qdrant_service.py    vector index
│   └── redis_client.py      Redis connection
└── utils/security.py        session JWTs, token encryption
```

Next: [3. The analysis engine](03-analysis-engine.md)
