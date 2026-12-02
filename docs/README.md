# Aegis Documentation: Start Here

These docs are written so you can understand the whole project, from "what is this?" down to individual design decisions, by reading them alone. Each chapter builds on the previous one, so read them in order the first time.

## Reading order

| # | Chapter | You will learn | Time |
|---|---|---|---|
| 1 | [Overview](01-overview.md) | What problem Aegis solves, the core security vocabulary, and what a user actually does | 10 min |
| 2 | [Architecture](02-architecture.md) | Every component, why each database exists, and the end-to-end flows | 20 min |
| 3 | [The analysis engine](03-analysis-engine.md) | How code becomes a graph, how attack paths and findings are computed, how the AI is used | 30 min |
| 4 | [Pull-request review](04-pr-review.md) | How a PR is compared against the last scan to find newly introduced risk | 10 min |
| 5 | [Jobs and real-time progress](05-jobs-and-realtime.md) | The Postgres job queue, workers, crash recovery, Redis pub/sub and WebSockets | 15 min |
| 6 | [Security model](06-security.md) | How Aegis protects users, tokens and itself | 15 min |
| 7 | [Data model and API](07-data-model-and-api.md) | Every table and every endpoint | 15 min |
| 8 | [Frontend](08-frontend.md) | How the Next.js app is organised and how each screen gets its data | 10 min |
| 9 | [Operations](09-operations.md) | Configuration, running locally, testing, troubleshooting, scaling | 10 min |
| 10 | [Interview guide](10-interview-guide.md) | Pitches, likely questions with answers, trade-offs and limitations | 20 min |

## Aegis in five sentences

1. Aegis is a web app where you sign in with GitHub, import a repository, and get an **architectural security review** of it.
2. A background worker clones the repo and parses every Python, JavaScript/TypeScript and Go file with **Tree-sitter** into "entities": HTTP routes, functions, database calls, shell commands, outbound HTTP calls, secrets and so on.
3. Those entities are linked into a **call graph** (stored in **Neo4j**), and a **rules engine** walks it to find routes that can reach dangerous operations: for example, a public endpoint whose helper eventually runs a shell command.
4. **Gemini**, driven by a small **LangGraph** workflow, then reasons over a compact summary of that graph to add architectural insights; everything is saved in **PostgreSQL** and streamed live to the browser over **WebSockets**.
5. For pull requests, Aegis compares the graph before and after the change and reports only the risk the PR introduces, such as "authentication removed from `DELETE /admin/users/{id}`".

## One picture

```mermaid
flowchart LR
    User[User in browser] --> FE[Next.js frontend]
    FE --> API[FastAPI API]
    API --> PG[(PostgreSQL)]
    Worker[Analysis worker] --> PG
    Worker --> GH[GitHub]
    Worker --> Graph[(Neo4j graph)]
    Worker --> Vec[(Qdrant vectors)]
    Worker --> AI[Gemini]
    Worker -->|progress events| Redis[(Redis)]
    Redis --> API
    API -->|WebSocket| FE
```

## Glossary (quick reference)

| Term | Meaning in this project |
|---|---|
| **Entity** | Something security-relevant found in code: a route, function, class, database call, shell command, outbound call, crypto usage, secret or weakness. Each has a file, a line range and metadata. |
| **Route / entry point** | An HTTP endpoint such as `POST /exec`. This is where attackers start. |
| **Sink** | A dangerous operation: database access, command execution, `eval`, unsafe deserialization, file deletion. This is where damage happens. |
| **Call graph** | Nodes are entities; an edge `A → B` means A calls or contains B. |
| **Attack path** | A chain of edges from a route to a sink, for example `POST /exec → execute → run_cmd → subprocess.run`. |
| **Blast radius** | Everything reachable from one entity (downstream), or everything that can reach it (upstream). |
| **Trust boundary** | A place where data crosses from less trusted to more trusted (internet → API, API → database). Authentication is the usual guard. |
| **Finding** | A reported issue with a severity, a description, a location and a recommendation. Comes from the **rules** (deterministic) or the **LLM**. |
| **Analysis / job** | One run of a full scan or PR review. Stored as a row in `analyses`, which doubles as the job queue. |
| **Snapshot** | The cached extraction result of one file, keyed by its content hash, used to skip unchanged files. |
| **Worker** | A process that takes queued analyses and runs them. |

## Where the code lives

```text
backend/app/
  api/            HTTP + WebSocket endpoints, auth dependencies
  core/           settings, database engine, schema upgrades, cache
  intelligence/   the analysis engine (parser, graph, rules, LLM, embeddings, pipeline, PR analyzer)
  models/         SQLAlchemy tables
  services/       git, GitHub, tokens, jobs, events, Neo4j, Qdrant, Redis, diff parsing
  worker.py       the job runner
  main.py         FastAPI app, middleware, startup
backend/tests/    unit and integration tests + an intentionally vulnerable sample repo
frontend/         Next.js app (pages in app/, UI in components/, API client in lib/)
docker/           docker-compose.yml for the full stack
```
