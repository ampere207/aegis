<div align="center">

# 🛡️ Aegis

### AI-native architectural security intelligence for your codebase

**Aegis reads your repository like a staff security architect would:** it parses every file into a semantic map, builds a knowledge graph of trust boundaries, and asks an LLM to reason about *how an attacker would move through your system*, not just which line has a bug.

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
[**Architecture**](docs/architecture.md) ·
[**Roadmap**](#-roadmap)

</div>

---

## 💡 Why Aegis?

Traditional scanners find **lines**. Real breaches happen across **boundaries**.

An internal service that trusts an unvalidated token. A low-privilege worker with a path to an admin datastore. A middleware change in a PR that silently widens who can reach a sensitive route. None of these show up as a single "vulnerable line", yet they're exactly what attackers exploit.

Aegis is built to find those:

| | Traditional SAST | **Aegis** |
|---|---|---|
| Unit of analysis | A line or function | **The whole system graph** |
| Finds | XSS, SQLi, known patterns | **Trust boundary violations, privilege propagation, attack paths** |
| Context fed to reasoning | Raw source text | **Structured semantic entities + relationships** |
| Answers "what breaks if this is compromised?" | ❌ | ✅ **Blast-radius traversal** |
| PR review | Re-scan everything | ✅ **Diff-scoped architectural review** |

---

## ✨ Features

<table>
<tr>
<td width="50%" valign="top">

### 🔍 Semantic code extraction
Tree-sitter parses **Python, JavaScript, TypeScript, TSX and Go**. Language-aware extractors pull out API routes, service calls, classes, functions, and security-relevant imports (`hashlib`, `hmac`, `ssl`, `secrets`, `cryptography`).

</td>
<td width="50%" valign="top">

### 🕸️ Security knowledge graph
Every entity becomes a `SecurityEntity` node in **Neo4j**, linked to its repository and to each other. The graph is the reasoning substrate, not just storage.

</td>
</tr>
<tr>
<td valign="top">

### 🧠 LLM architectural reasoning
A **LangGraph** state machine drives **Gemini** with a tightly scoped prompt: trust boundaries, privilege propagation, dangerous assumptions, attack paths. Output is structured JSON findings with severity.

</td>
<td valign="top">

### 💥 Blast radius & attack paths
Graph queries trace **downstream impact** from any compromised entity and surface **paths from unauthenticated sources to sensitive sinks**.

</td>
</tr>
<tr>
<td valign="top">

### 🔀 PR architectural review
Fetches a PR's unified diff, filters to files touching `auth`, `middleware`, `gateway`, `policy`, `config` and friends, and runs a **focused review** on just the changed trust boundaries.

</td>
<td valign="top">

### ⚡ Real-time progress
Analyses run off the request path. The UI subscribes over **WebSocket** and streams stages live: `started → parsing → graph → reasoning → completed`.

</td>
</tr>
<tr>
<td valign="top">

### 🗺️ Interactive graph explorer
A **React Flow** canvas with Dagre auto-layout lets you pan, zoom, and click through your system's security graph.

</td>
<td valign="top">

### 🔐 GitHub-native
One-click **GitHub OAuth**, repository discovery, and import. Sessions are issued as an `httpOnly` JWT cookie; all sensitive work stays on the backend.

</td>
</tr>
</table>

---

## 🔬 How it works

```mermaid
flowchart LR
    subgraph Ingest["① Ingest"]
        A[GitHub repo] -->|git clone --depth 1| B[Workspace]
    end

    subgraph Understand["② Understand"]
        B --> C[Tree-sitter<br/>parser]
        C --> D[Language<br/>extractors]
        D --> E[Semantic<br/>entities]
    end

    subgraph Model["③ Model"]
        E --> F[(Neo4j<br/>security graph)]
        E --> G[(Qdrant<br/>vectors)]
    end

    subgraph Reason["④ Reason"]
        F --> H[LangGraph<br/>workflow]
        H --> I[Gemini]
        I --> J[Structured<br/>findings]
    end

    J --> K[(PostgreSQL)]
    J -.->|WebSocket| L[Live dashboard]

    style Reason fill:#2d1b4e,stroke:#8E75B2,color:#fff
    style Model fill:#0f2a3d,stroke:#4581C3,color:#fff
```

Aegis runs **two analysis products on one control plane**:

<table>
<tr>
<th>🏛️ Full-repository analysis</th>
<th>🔀 Pull-request review</th>
</tr>
<tr>
<td valign="top">

1. Clone the repo into persistent storage
2. Parse and extract semantic entities
3. Build the Neo4j security graph
4. Reason over graph context with Gemini
5. Persist findings and index entities
6. Visualize in the graph explorer

</td>
<td valign="top">

1. Fetch the unified diff from GitHub
2. Split it into files and hunks
3. Flag architecturally sensitive paths
4. Send only impacted context to Gemini
5. Broadcast focused findings live

</td>
</tr>
</table>

Both share identity, persistence, and real-time delivery, but differ in input shape and reasoning scope. For sequence diagrams and a deeper walkthrough, see **[docs/architecture.md](docs/architecture.md)**.

---

## 🧱 Tech stack

<table>
<tr><th align="left">Layer</th><th align="left">Technology</th><th align="left">Role</th></tr>
<tr><td>🎨 Frontend</td><td>Next.js 15 · React 18 · Tailwind v4 · Radix UI · Zustand</td><td>Dark-first dashboard, auth/repo state</td></tr>
<tr><td>📊 Visualization</td><td>@xyflow/react · Dagre · Monaco Editor</td><td>Graph explorer, code intelligence view</td></tr>
<tr><td>⚙️ API</td><td>FastAPI · Pydantic v2 · SQLAlchemy 2 (async) · Alembic</td><td>Auth, repos, orchestration, WebSockets</td></tr>
<tr><td>🌳 Parsing</td><td>Tree-sitter (Python, JS, TS, TSX, Go)</td><td>Syntax trees → semantic entities</td></tr>
<tr><td>🧠 Reasoning</td><td>LangGraph · LangChain · Google Gemini</td><td>Architectural security findings</td></tr>
<tr><td>🕸️ Graph</td><td>Neo4j 5</td><td>Security knowledge graph, blast radius, attack paths</td></tr>
<tr><td>🧭 Vectors</td><td>Qdrant</td><td>Semantic entity index (1536-dim)</td></tr>
<tr><td>🗄️ Storage</td><td>PostgreSQL 15 · Redis 7</td><td>System of record · response caching</td></tr>
<tr><td>📦 Infra</td><td>Docker Compose</td><td>One-command local stack</td></tr>
</table>

---

## 🚀 Quickstart

### Prerequisites

- 🐳 **Docker** and **Docker Compose**
- 🐙 A **GitHub OAuth App** ([create one](https://github.com/settings/developers)) with callback URL `http://localhost:8000/api/auth/callback`
- 🔑 A **Gemini API key** ([get one](https://aistudio.google.com/app/apikey))

### 1. Clone

```bash
git clone https://github.com/ampere207/aegis.git
```

```bash
cd aegis
```

### 2. Configure

Docker Compose reads its environment from `docker/.env`:

```bash
cp .env.example docker/.env
```

Then fill in your secrets:

```dotenv
GITHUB_CLIENT_ID=your_client_id
GITHUB_CLIENT_SECRET=your_client_secret
GEMINI_API_KEY=your_gemini_key        # not in .env.example, add it
NEO4J_PASSWORD=change-me              # must match NEO4J_AUTH in docker-compose.yml
```

### 3. Launch

```bash
./scripts/start-dev.sh
```

That's it. The whole stack comes up:

| Service | URL |
|---|---|
| 🖥️ Frontend | http://localhost:3000 |
| ⚙️ API | http://localhost:8000 |
| 📖 Interactive API docs | http://localhost:8000/docs |
| 🕸️ Neo4j Browser | http://localhost:7474 |
| 🧭 Qdrant Dashboard | http://localhost:6333/dashboard |

### 4. Analyze your first repo

1. Open **http://localhost:3000** and **Sign in with GitHub**
2. Go to **Dashboard → Import** and pick a repository
3. Open the repo and watch the analysis stream in live ⚡
4. Explore the **graph**, review **findings**, or paste a **PR number** for a focused review

---

## ⚙️ Configuration

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | — *(required)* | Async Postgres DSN (`postgresql+asyncpg://…`) |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis connection |
| `NEO4J_URI` / `NEO4J_USER` / `NEO4J_PASSWORD` | — | Neo4j Bolt connection |
| `QDRANT_URL` | — | Qdrant HTTP endpoint |
| `GITHUB_CLIENT_ID` / `GITHUB_CLIENT_SECRET` | — | GitHub OAuth app credentials |
| `GEMINI_API_KEY` | — | Enables AI reasoning (skipped gracefully if unset) |
| `GEMINI_MODEL` | `gemini-1.5-pro` | Model used by the reasoning workflow |
| `FRONTEND_ORIGIN` | `http://localhost:3000` | Allowed CORS origin |
| `BACKEND_ORIGIN` | `http://localhost:8000` | Public backend URL (OAuth redirects) |
| `REPOS_STORAGE_PATH` | `/repos_storage` | Where cloned repositories live |

---

## 📡 API reference

<details open>
<summary><b>🔐 Auth</b> · <code>/api/auth</code></summary>

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/auth/login` | Redirect to GitHub OAuth |
| `GET` | `/api/auth/callback` | OAuth callback, sets `aegis_session` cookie |
| `GET` | `/api/auth/me` | Current user, or `{authenticated: false}` |
| `POST` | `/api/store-token` | Store a GitHub token for the session |

</details>

<details open>
<summary><b>📦 Repositories</b> · <code>/api/repos</code></summary>

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/repos/available` | GitHub repos visible to your token (`?q=` to filter) |
| `GET` | `/api/repos/imported` | Repositories you've imported |
| `POST` | `/api/repos/import` | Import a repo and schedule ingestion |
| `GET` | `/api/repos/{id}` | Repository details |
| `GET` | `/api/repos/{id}/status` | Latest analysis status |
| `GET` | `/api/repos/{id}/analysis` | Analysis history |
| `POST` | `/api/repos/{id}/analyze` | Trigger a full analysis |
| `POST` | `/api/repos/{id}/pr/{pr_number}/analyze` | Trigger a PR architectural review |

</details>

<details open>
<summary><b>🕸️ Graph intelligence</b></summary>

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/repos/{id}/graph` | Nodes and edges for the graph explorer |
| `GET` | `/api/repos/{id}/blast-radius/{entity_id}` | Downstream impact (`?depth=3`) |
| `GET` | `/api/repos/{id}/attack-paths` | Unauthenticated source → sensitive sink paths |

</details>

<details open>
<summary><b>⚡ Real-time</b></summary>

| Protocol | Endpoint | Events |
|---|---|---|
| `WS` | `/api/ws/analysis/{repo_id}` | `started` · `parsing` · `graph` · `reasoning` · `completed` · `failed` |

</details>

---

## 📂 Project structure

```text
aegis/
├── backend/                     FastAPI service
│   ├── app/
│   │   ├── api/                 auth · repos · websockets · token store
│   │   ├── core/                config · async DB · cache
│   │   ├── intelligence/        🧠 the brain
│   │   │   ├── parser/          Tree-sitter engine + language extractors
│   │   │   ├── graph/           entity → Neo4j graph builder
│   │   │   ├── reasoning/       LangGraph + Gemini workflow
│   │   │   ├── pipeline.py      full-repo analysis orchestration
│   │   │   └── pr_analyzer.py   diff-scoped PR review
│   │   ├── models/              SQLAlchemy: users, repos, analyses, findings, PRs
│   │   ├── schemas/             Pydantic I/O models
│   │   └── services/            GitHub · ingestion · diff · Neo4j · Qdrant · Redis
│   ├── alembic/                 database migrations
│   └── pyproject.toml
├── frontend/                    Next.js 15 App Router
│   ├── app/                     landing · dashboard · import · repo/[id]
│   ├── components/
│   │   ├── intelligence/        GraphExplorer · PRAnalysisWorkspace ·
│   │   │                        MonacoIntelligenceView · AnalysisHistoryTimeline
│   │   └── ui/                  shadcn-style primitives
│   └── store/                   Zustand auth + repo stores
├── docker/docker-compose.yml    the whole stack, one command
├── docs/architecture.md         deep-dive design doc
└── scripts/start-dev.sh
```

---

## 🛠️ Local development (without Docker)

Run the data services with Compose, then run the apps natively for faster iteration:

```bash
docker compose -f docker/docker-compose.yml up -d postgres redis neo4j qdrant
```

**Backend**

```bash
cd backend && poetry install && poetry run uvicorn app.main:app --reload --port 8000
```

**Frontend**

```bash
cd frontend && npm install && npm run dev
```

> [!NOTE]
> When running natively, point `DATABASE_URL`, `NEO4J_URI`, etc. at `localhost` instead of the Compose service names, and update the `/api` rewrite target in `frontend/next.config.js` from `http://backend:8000` to `http://localhost:8000`.

---

## 🗺️ Roadmap

- [x] **Phase 1:** Monorepo foundation, FastAPI + Next.js skeletons, Docker stack
- [x] **Phase 2:** GitHub OAuth, repository import, async ingestion, live WebSocket status
- [x] **Phase 3:** Tree-sitter extraction, Neo4j security graph, LangGraph/Gemini reasoning, PR review
- [ ] Durable job queue and worker pool (replace in-process background tasks)
- [ ] Shared pub/sub for WebSockets to enable horizontal scaling
- [ ] WebSocket authentication
- [ ] Real embeddings in Qdrant (currently placeholder vectors)
- [ ] Go extractor and deeper data-flow analysis
- [ ] Multi-step reasoning graph (triage → deep-dive → remediation)
- [ ] GitHub App with automatic PR comments

---

## 🤝 Contributing

Contributions, issues, and ideas are welcome.

1. Fork the repo and create a branch: `git checkout -b feat/amazing-idea`
2. Commit your changes
3. Open a pull request describing what you changed and why

New to the codebase? Start with [`docs/architecture.md`](docs/architecture.md). Its **"What Actually Matters Most"** section is a guided tour of the key files.

---

<div align="center">

**Built to make attackers' favorite blind spots visible.** 🛡️

<sub>If Aegis helped you, consider giving it a ⭐</sub>

</div>
