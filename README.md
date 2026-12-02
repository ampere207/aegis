<div align="center">

# 🛡️ Aegis

### AI-native architectural security intelligence for your codebase

**Aegis reads your repository like a staff security architect would:** it parses every file into a semantic map, builds a call graph of entry points, trust boundaries and dangerous sinks, traces how an attacker could move through it, and asks an LLM to reason about the architecture, not just which line has a bug.

<br/>

![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-15-000000?style=for-the-badge&logo=nextdotjs&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-5-3178C6?style=for-the-badge&logo=typescript&logoColor=white)
<br/>
![Neo4j](https://img.shields.io/badge/Neo4j-graph-4581C3?style=for-the-badge&logo=neo4j&logoColor=white)
![Qdrant](https://img.shields.io/badge/Qdrant-vectors-DC244C?style=for-the-badge&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-15-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-7-DC382D?style=for-the-badge&logo=redis&logoColor=white)
![Gemini](https://img.shields.io/badge/Gemini-LangGraph-8E75B2?style=for-the-badge&logo=googlegemini&logoColor=white)

<br/>

[**Features**](#-features) ·
[**How it works**](#-how-it-works) ·
[**Quickstart**](#-quickstart) ·
[**API**](#-api-reference) ·
[**Security**](#-security-model) ·
[**Docs**](docs/README.md) ·
[**Testing**](#-testing)

</div>

---

## 💡 Why Aegis?

Traditional scanners find **lines**. Real breaches happen across **boundaries**.

An internal service that trusts an unvalidated token. A public endpoint whose helper eventually shells out. A middleware change in a PR that silently removes authentication from a route. None of these is a single "vulnerable line", yet they are exactly what attackers exploit.

| | Traditional SAST | **Aegis** |
|---|---|---|
| Unit of analysis | A line or function | **The whole system's call graph** |
| Finds | Known patterns | **Public routes reaching sinks, inconsistent auth, injection paths, auth removed in PRs** |
| Context given to the LLM | Raw source text | **Prioritized graph summary + reachability, as untrusted data** |
| "What breaks if this is compromised?" | ❌ | ✅ **Blast radius, both directions** |
| PR review | Re-scan everything | ✅ **Base-vs-head graph delta** |
| Works without an LLM | n/a | ✅ **Deterministic graph rules always run** |

---

## ✨ Features

<table>
<tr>
<td width="50%" valign="top">

### 🔍 Multi-language semantic extraction
Tree-sitter parses **Python, JavaScript, TypeScript/TSX and Go**. Extractors understand **FastAPI, Flask, Express, Fastify, NestJS, Next.js route handlers, net/http, gin, chi and echo**, and detect per-route **authentication** (decorators, `Depends(...)`, middleware, guards, router groups).

</td>
<td width="50%" valign="top">

### 🕸️ Security knowledge graph
Routes, functions, data-store calls, command execution, outbound HTTP, crypto usage and secrets become nodes; calls become `CALLS`/`USES` edges. The graph is built in-process and mirrored to **Neo4j** with batched `UNWIND` writes.

</td>
</tr>
<tr>
<td valign="top">

### 🎯 Deterministic attack-path rules
BFS reachability finds **public routes that reach dangerous sinks**, **SQL/NoSQL injection** reachable from requests, **inconsistent access control** (one sink reachable from both public and protected routes), **hardcoded secrets**, **weak crypto**, **disabled TLS/JWT verification** and SSRF surface.

</td>
<td valign="top">

### 🧠 LLM architectural reasoning
A **LangGraph** workflow (`architect → validate → retry`) gives **Gemini** a budgeted, risk-ranked graph summary. Output is schema-validated with Pydantic, malformed JSON gets one corrective retry, and repository content is fenced as untrusted data to resist **prompt injection**.

</td>
</tr>
<tr>
<td valign="top">

### 🔀 PR graph-delta review
Changed files are re-extracted at the PR head and merged over the last scan: Aegis reports **authentication removed from a route**, **new public routes**, **attack paths that only exist after the change**, and an AI review of the most relevant hunks. Post the result **as a PR comment** in one click.

</td>
<td valign="top">

### 💥 Blast radius & attack paths
Click any node to see **what it can reach** (downstream) or **who can reach it** (upstream), with hop distances. Attack paths render as clickable chains that jump straight to the code.

</td>
</tr>
<tr>
<td valign="top">

### ⚙️ Durable job queue
Analyses are rows in Postgres claimed with `FOR UPDATE SKIP LOCKED`. Heartbeats detect crashed workers and **re-queue jobs** automatically. Run the worker embedded or as separate processes. Re-scans are **incremental**: unchanged files reuse cached extraction.

</td>
<td valign="top">

### ⚡ Live progress, horizontally scalable
Workers publish progress to **Redis pub/sub**, and every API instance relays it to its own **authenticated WebSocket** clients. Late joiners get a snapshot of in-flight work.

</td>
</tr>
<tr>
<td valign="top">

### 🔎 Semantic search
Entities and code snippets are embedded (**Gemini embeddings**, or a built-in **offline hashing embedder**) into **Qdrant**. Ask *"where are shell commands built?"* and jump to the result.

</td>
<td valign="top">

### 🗺️ Investigation UI
Dagre-laid-out **React Flow** graph, **Monaco** code view with inline security annotations, findings filters (severity, rules vs AI), PR workspace and analysis history.

</td>
</tr>
</table>

---

## 🔬 How it works

```mermaid
flowchart LR
    subgraph Ingest["① Ingest"]
        A[GitHub repo] -->|token-scoped shallow clone| B[Workspace]
    end

    subgraph Understand["② Understand"]
        B --> C[Tree-sitter]
        C --> D[Extractors<br/>routes · auth · sinks]
        D --> E[(File snapshots<br/>incremental cache)]
    end

    subgraph Model["③ Model"]
        D --> F[Call graph]
        F --> G[(Neo4j)]
        F --> H[(Qdrant)]
    end

    subgraph Reason["④ Reason"]
        F --> I[Rules engine<br/>attack paths]
        I --> J[LangGraph + Gemini]
    end

    I --> K[(PostgreSQL findings)]
    J --> K
    K -.->|Redis pub/sub → WebSocket| L[Live UI]

    style Reason fill:#2d1b4e,stroke:#8E75B2,color:#fff
    style Model fill:#0f2a3d,stroke:#4581C3,color:#fff
```

<table>
<tr>
<th>🏛️ Full-repository analysis</th>
<th>🔀 Pull-request review</th>
</tr>
<tr>
<td valign="top">

1. Worker claims the job, syncs the repo (clone or fetch)
2. Parse changed files; reuse snapshots for the rest
3. Build the call graph and write it to Neo4j
4. Compute attack paths and rule findings
5. Embed entities into Qdrant
6. LLM reasons over a ranked graph summary
7. Persist findings, broadcast completion

</td>
<td valign="top">

1. Fetch PR metadata and the unified diff
2. Re-extract changed files at the head commit
3. Build base and head graphs from snapshots
4. Diff: entities, auth changes, new attack paths
5. Keep only findings introduced by the change
6. LLM reviews delta + prioritized hunks
7. Persist, broadcast, optionally comment on GitHub

</td>
</tr>
</table>

For the full design, worked examples and trade-offs, see the **[documentation](docs/README.md)**.

---

## 📚 Documentation

The [`docs/`](docs/README.md) folder is a complete guide to the project, meant to be read in order:

| # | Chapter | What it covers |
|---|---|---|
| 1 | [Overview](docs/01-overview.md) | The problem, security vocabulary, a worked example, what users do |
| 2 | [Architecture](docs/02-architecture.md) | Components, why each datastore, end-to-end flows, directory map |
| 3 | [Analysis engine](docs/03-analysis-engine.md) | Parsing, extraction, auth detection, call graph, rules, LLM, embeddings |
| 4 | [PR review](docs/04-pr-review.md) | Graph-delta review of pull requests |
| 5 | [Jobs & real-time](docs/05-jobs-and-realtime.md) | Postgres job queue, crash recovery, Redis pub/sub, WebSockets |
| 6 | [Security model](docs/06-security.md) | Threats and the control for each |
| 7 | [Data model & API](docs/07-data-model-and-api.md) | Every table and endpoint |
| 8 | [Frontend](docs/08-frontend.md) | Screens, data flow, components |
| 9 | [Operations](docs/09-operations.md) | Configuration, running, testing, troubleshooting, scaling |
| 10 | [Interview guide](docs/10-interview-guide.md) | Pitches, Q&A, trade-offs, limitations |

---

## 🧱 Tech stack

<table>
<tr><th align="left">Layer</th><th align="left">Technology</th><th align="left">Role</th></tr>
<tr><td>🎨 Frontend</td><td>Next.js 15 · React 18 · Tailwind v4 · Radix UI · Zustand</td><td>Dashboard, repo workspace, auth state</td></tr>
<tr><td>📊 Visualization</td><td>@xyflow/react · Dagre · Monaco Editor</td><td>Graph explorer, annotated code view</td></tr>
<tr><td>⚙️ API</td><td>FastAPI · Pydantic v2 · SQLAlchemy 2 (async)</td><td>Auth, ownership-checked REST, WebSockets</td></tr>
<tr><td>🧵 Jobs</td><td>Postgres queue (<code>SKIP LOCKED</code>) · heartbeats</td><td>Durable, horizontally scalable workers</td></tr>
<tr><td>🌳 Parsing</td><td>Tree-sitter 0.23 (Python, JS, TS, TSX, Go)</td><td>Syntax trees → entities + call sites</td></tr>
<tr><td>🧠 Reasoning</td><td>LangGraph · LangChain · Google Gemini</td><td>Validated architectural findings</td></tr>
<tr><td>🕸️ Graph</td><td>Neo4j 5</td><td>Knowledge graph, blast radius, attack paths</td></tr>
<tr><td>🧭 Vectors</td><td>Qdrant · Gemini / local embeddings</td><td>Semantic search</td></tr>
<tr><td>🗄️ State</td><td>PostgreSQL 15 · Redis 7</td><td>System of record · cache + pub/sub</td></tr>
<tr><td>📦 Infra</td><td>Docker Compose</td><td>API, worker, frontend and datastores</td></tr>
</table>

---

## 🚀 Quickstart

### Prerequisites

- 🐳 **Docker** and **Docker Compose**
- 🐙 A **GitHub OAuth App** ([create one](https://github.com/settings/developers)) with callback URL `http://localhost:8000/api/auth/callback`
- 🔑 Optional: a **Gemini API key** ([get one](https://aistudio.google.com/app/apikey)). Without it, Aegis still runs every graph rule and uses local embeddings.

### 1. Clone

```bash
git clone https://github.com/ampere207/aegis.git
```

```bash
cd aegis
```

### 2. Configure

```bash
cp .env.example docker/.env
```

Fill in at least:

```dotenv
SECRET_KEY=<python -c "import secrets; print(secrets.token_urlsafe(48))">
GITHUB_CLIENT_ID=your_client_id
GITHUB_CLIENT_SECRET=your_client_secret
GEMINI_API_KEY=your_gemini_key        # optional
```

### 3. Launch

```bash
./scripts/start-dev.sh
```

| Service | URL |
|---|---|
| 🖥️ Frontend | http://localhost:3000 |
| ⚙️ API · health | http://localhost:8000/health |
| 📖 Interactive API docs | http://localhost:8000/docs |
| 🕸️ Neo4j Browser | http://localhost:7474 |
| 🧭 Qdrant Dashboard | http://localhost:6333/dashboard |

### 4. Analyze your first repo

1. Open **http://localhost:3000** and **Sign in with GitHub**
2. **Import** a repository: Aegis clones it and starts a full scan
3. Watch progress live, then explore **Findings**, **Security graph**, **Attack paths** and **Code**
4. Open **PR reviews**, pick a pull request and run a graph-delta review

---

## ⚙️ Configuration

| Variable | Default | Description |
|---|---|---|
| `APP_ENV` | `development` | `production` enforces a strong `SECRET_KEY`, secure cookies and HSTS |
| `SECRET_KEY` | — | Signs sessions; derives the token-encryption key. **Required in production** |
| `TOKEN_ENCRYPTION_KEY` | derived | Optional dedicated Fernet key for GitHub tokens at rest |
| `DATABASE_URL` | — *(required)* | Async Postgres DSN (`postgresql+asyncpg://…`) |
| `REDIS_URL` | `redis://localhost:6379/0` | Cache and cross-process events |
| `NEO4J_URI` / `NEO4J_USER` / `NEO4J_PASSWORD` | — | Graph database (optional; falls back to snapshots) |
| `QDRANT_URL` | — | Vector index (optional; needed for semantic search) |
| `GITHUB_CLIENT_ID` / `GITHUB_CLIENT_SECRET` | — | GitHub OAuth app |
| `GEMINI_API_KEY` | — | Enables AI reasoning and Gemini embeddings |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Reasoning model |
| `GEMINI_EMBEDDING_MODEL` | `models/text-embedding-004` | Embedding model |
| `LLM_CONTEXT_CHARS` | `60000` | Context budget for the LLM |
| `FRONTEND_ORIGIN` / `BACKEND_ORIGIN` | `http://localhost:3000` / `:8000` | CORS, WebSocket origin check, OAuth redirect |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1,backend,0.0.0.0` | Trusted `Host` headers |
| `EMBEDDED_WORKER` | `true` | Run a worker inside the API (Compose uses a separate `worker` service) |
| `WORKER_CONCURRENCY` | `1` | Jobs processed in parallel per worker |
| `MAX_REPO_SIZE_MB` / `MAX_FILE_BYTES` / `MAX_FILES` | `500` / `512KB` / `5000` | Ingestion limits |

---

## 📡 API reference

Every `/api/repos/{id}/…` route returns **404 unless the repository belongs to you**. State-changing requests require the `X-Requested-With: aegis` header.

<details open>
<summary><b>🔐 Auth</b></summary>

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/auth/login` | Redirect to GitHub OAuth (sets a CSRF `state` cookie) |
| `GET` | `/api/auth/callback` | Verifies `state`, stores the token encrypted, sets the session cookie |
| `GET` | `/api/auth/me` | Current user, or `{authenticated: false}` |
| `POST` | `/api/auth/logout` | Revokes **all** sessions and forgets the GitHub token |
| `POST` | `/api/store-token` | Store a PAT (must belong to the signed-in GitHub account) |

</details>

<details open>
<summary><b>📦 Repositories & analyses</b></summary>

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/repos/available` | Your GitHub repos (paginated), flagged if imported |
| `GET` | `/api/repos/imported` | Imported repos with their latest analysis and severity counts |
| `POST` | `/api/repos/import` | `{full_name}`; metadata is re-fetched from GitHub, then a scan is queued |
| `GET` / `DELETE` | `/api/repos/{id}` | Details and history / remove everything for the repo |
| `POST` | `/api/repos/{id}/analyze` | Queue a full scan (deduplicated while one is active) |
| `GET` | `/api/repos/{id}/status` · `/analysis` | Latest status · history |
| `GET` | `/api/repos/{id}/analyses/{aid}` | One analysis with summary and findings |
| `GET` | `/api/repos/{id}/findings` | Findings of the latest (or `?analysis_id=`) scan |

</details>

<details open>
<summary><b>🔀 Pull requests</b></summary>

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/repos/{id}/pulls` | Open/closed PRs with their latest review |
| `POST` | `/api/repos/{id}/pr/{n}/analyze` | Queue a graph-delta review |
| `GET` | `/api/repos/{id}/pr/{n}/analysis` | Latest review with findings |
| `POST` | `/api/repos/{id}/pr/{n}/comment` | Post the review as a PR comment |

</details>

<details open>
<summary><b>🕸️ Graph, code & search</b></summary>

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/repos/{id}/graph` | Nodes and edges (Neo4j, or snapshot fallback) |
| `GET` | `/api/repos/{id}/blast-radius/{node}` | `?direction=downstream\|upstream&depth=1..8` |
| `GET` | `/api/repos/{id}/attack-paths` | Route → sink chains with severity |
| `GET` | `/api/repos/{id}/files` · `/file?path=` | Analysed files · source + entities (traversal-safe) |
| `GET` | `/api/repos/{id}/search?q=` | Semantic search over entities |
| `WS` | `/api/ws/analysis/{id}` | Authenticated progress stream (`queued → cloning → parsing → graph → rules → indexing → reasoning → completed`) |

</details>

---

## 🔒 Security model

Aegis handles source code and GitHub tokens, so it is built defensively:

- **Ownership on every resource**: repository routes, graph queries and the WebSocket all verify the repo belongs to the caller (404 otherwise, no ID probing).
- **OAuth `state`** in a short-lived `HttpOnly` cookie, compared in constant time.
- **Sessions**: HS256 JWT signed with `SECRET_KEY` (not the GitHub secret), `HttpOnly`, `SameSite=Lax`, `Secure` in production, and **revocable** through a per-user session version bumped on logout.
- **Tokens encrypted at rest** (Fernet); legacy plaintext rows are re-encrypted on first use.
- **CSRF**: custom-header requirement plus Origin check on state-changing requests; WebSocket Origin check.
- **Hardened cloning**: URL built from a validated `owner/name`; token passed via scoped `http.extraHeader` in env (never in argv or `.git/config`); https only, no prompts, no hooks, no submodules, size limits.
- **Safe parsing**: code is parsed, never executed; symlinks and paths escaping the workspace are ignored.
- **Prompt-injection resistance**: repository content is fenced and sanitized; output is schema-validated.
- **Trusted hosts, security headers, parameterized Cypher** (relationship types from an allow-list, bounded depths).

---

## 📂 Project structure

```text
aegis/
├── backend/
│   ├── app/
│   │   ├── api/                 auth · repos · ws · deps (ownership) · store_token
│   │   ├── core/                config · db · schema upgrades · cache
│   │   ├── intelligence/
│   │   │   ├── parser/          Tree-sitter engine, patterns, python/typescript/go extractors
│   │   │   ├── graph/           in-memory security graph (call graph builder)
│   │   │   ├── analysis/        deterministic rules + attack paths
│   │   │   ├── reasoning/       LangGraph workflow (architect → validate → retry)
│   │   │   ├── context.py       budgeted, risk-ranked LLM context
│   │   │   ├── embeddings.py    Gemini / local hashing embedders
│   │   │   ├── pipeline.py      full-repo analysis (incremental)
│   │   │   └── pr_analyzer.py   graph-delta PR review
│   │   ├── models/              users, repos, analyses (job queue), findings, PRs, file snapshots
│   │   ├── services/            git sync · GitHub · tokens · jobs · events · Neo4j · Qdrant · Redis
│   │   ├── worker.py            durable worker (`python -m app.worker`)
│   │   └── main.py              app, lifespan, CSRF + security middleware
│   ├── tests/                   unit + API/worker integration tests, vulnerable fixture repo
│   └── alembic/                 migration delegating to app.core.schema
├── frontend/
│   ├── app/                     landing · dashboard · import · repo/[id] workspace
│   ├── components/intelligence/ GraphExplorer · CodeExplorer (Monaco) · FindingsPanel ·
│   │                            AttackPaths · PRAnalysisWorkspace · SemanticSearch · history
│   ├── hooks/                   useAnalysisSocket (auto-reconnect)
│   └── lib/                     typed API client, types, severity palette
├── docker/docker-compose.yml    datastores + API + worker + frontend
└── docs/                        10-chapter guide (start at docs/README.md)
```

---

## 🧪 Testing

```bash
cd backend && poetry install && poetry run pytest
```

The suite covers extractors for every supported framework, graph construction, rules and attack paths, the diff parser, LLM output validation and retry, incremental analysis, PR delta detection, token encryption, path traversal, and API-level checks for IDOR, CSRF, OAuth state, session revocation, WebSocket authorization and full worker runs. Tests use SQLite by default; point them at real services with:

```bash
TEST_DATABASE_URL=postgresql+asyncpg://aegis:aegis@localhost:5432/aegis TEST_REDIS_URL=redis://localhost:6379/0 TEST_NEO4J_URI=bolt://localhost:7687 TEST_NEO4J_PASSWORD=change-me TEST_QDRANT_URL=http://localhost:6333 poetry run pytest
```

---

## 🛠️ Local development (without Docker)

```bash
docker compose -f docker/docker-compose.yml up -d postgres redis neo4j qdrant
```

```bash
cd backend && poetry install && poetry run uvicorn app.main:app --reload --port 8000
```

```bash
cd frontend && npm install && BACKEND_INTERNAL_URL=http://localhost:8000 npm run dev
```

> [!NOTE]
> Point `DATABASE_URL`, `NEO4J_URI`, etc. at `localhost` in `backend/.env`. The API runs an embedded worker by default; start extra workers with `poetry run python -m app.worker`.

---

<div align="center">

**Built to make attackers' favorite blind spots visible.** 🛡️

<sub>If Aegis helped you, consider giving it a ⭐</sub>

</div>
