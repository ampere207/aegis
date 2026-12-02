# 7. Data Model and API

## PostgreSQL tables

```mermaid
erDiagram
    users ||--o{ github_connections : "has token"
    users ||--o{ repositories : imports
    repositories ||--o{ analyses : has
    repositories ||--o{ pull_requests : has
    repositories ||--o{ file_snapshots : caches
    pull_requests ||--o{ analyses : "reviewed by"
    analyses ||--o{ findings : produces
    analyses ||--o| analyses : "parent (previous scan)"
```

### `users`
| Column | Notes |
|---|---|
| `id` | Primary key |
| `github_id` | Unique; GitHub's numeric user id |
| `login`, `name`, `email`, `avatar_url` | Refreshed from GitHub on every sign-in |
| `session_version` | Incremented on logout to revoke all sessions |

### `github_connections`
| Column | Notes |
|---|---|
| `user_id` | Owner (one active row per user) |
| `access_token` | **Encrypted** (`enc:v1:…`); read only through `services/github_tokens.py` |
| `scope`, `token_type` | As returned by GitHub |

### `repositories`
| Column | Notes |
|---|---|
| `user_id` | The Aegis user who imported it. Unique together with `full_name` |
| `owner`, `name`, `full_name`, `html_url`, `description`, `visibility`, `default_branch`, `github_id` | Canonical metadata from GitHub |
| `last_commit_sha` | Commit analysed by the last full scan |

### `analyses` (also the job queue)
| Column | Notes |
|---|---|
| `repository_id`, `user_id` | What, and who requested it |
| `analysis_type` | `FULL`, `INCREMENTAL` (a full scan that reused snapshots), or `PR` |
| `pr_number`, `pull_request_id` | For PR reviews |
| `parent_id` | Previous completed scan |
| `status` | `PENDING` → `RUNNING` → `COMPLETED` / `FAILED` |
| `stage`, `progress` | Live progress (for example `graph`, 45) |
| `attempts`, `started_at`, `heartbeat_at`, `completed_at` | Queue bookkeeping and crash recovery |
| `error_message` | Why it failed |
| `head_sha` | Commit analysed |
| `summary` | JSON: statistics, attack paths, AI status (full scans), or delta and impacted files (PRs) |

### `findings`
| Column | Notes |
|---|---|
| `analysis_id` | Parent analysis |
| `title`, `description`, `severity`, `type` | `severity` ∈ critical/high/medium/low/info |
| `source` | `rules` or `llm` |
| `file_path`, `line_start` | Location (used for "jump to code") |
| `recommendation` | How to fix it |
| `fingerprint` | Stable identity of the issue |
| `extra_data` | JSON: related entity ids, path |

### `pull_requests`
GitHub PR number, title, state, base and head branch, head SHA, author, URL. Upserted on each review.

### `file_snapshots`
| Column | Notes |
|---|---|
| `repository_id`, `path` | Unique together |
| `sha256`, `extractor_version` | Cache key |
| `language`, `result` | JSON extraction result (entities + call sites) |

### Schema management

`core/schema.py:upgrade_schema()` runs at every startup. It calls `create_all` (creates missing tables), then runs a list of idempotent statements (`ADD COLUMN IF NOT EXISTS`, `CREATE INDEX IF NOT EXISTS`, swapping the old global unique constraint on `full_name` for a per-user one). It takes a Postgres advisory lock so the API and several workers can start at the same time safely. The Alembic migration (`alembic upgrade head`) calls the same function, so there's one source of truth, and databases created by older versions are upgraded in place.

## Neo4j graph

```text
(:Repository {id, name, owner})
   -[:CONTAINS]->
(:SecurityEntity {id: "<repo_id>:<entity_id>", repo_id, entity_id, name, type,
                  file_path, line_start, line_end, auth_required, method, path,
                  category, dynamic_query, write, …, meta_json})
(:SecurityEntity)-[:CALLS {reason}]->(:SecurityEntity)
(:SecurityEntity)-[:USES  {reason}]->(:SecurityEntity)
```

Constraints: unique `SecurityEntity.id` and `Repository.id`, plus an index on `SecurityEntity.repo_id`. The three main queries:

```cypher
-- Blast radius (downstream; upstream reverses the arrow)
MATCH (e:SecurityEntity {id: $id, repo_id: $repo_id})
MATCH p = (e)-[:CALLS|USES*1..6]->(other) WHERE other.repo_id = $repo_id
RETURN other, min(length(p)) AS distance ORDER BY distance

-- Attack paths
MATCH (src:SecurityEntity {repo_id: $repo_id, type: 'api_route'})
WHERE coalesce(src.auth_required, false) = false
MATCH (sink:SecurityEntity {repo_id: $repo_id})
WHERE sink.type IN ['database_operation', 'sensitive_operation']
MATCH p = shortestPath((src)-[:CALLS*1..12]->(sink))
RETURN src, sink, nodes(p)

-- Whole graph for the UI
MATCH (e:SecurityEntity {repo_id: $repo_id}) WHERE e.type IN $types RETURN e
```

## Qdrant

One collection per embedding provider (`aegis_entities_gemini_text_embedding_004`, `aegis_entities_local_hash_384`), cosine distance, with a payload index on `repo_id`. Payload: entity id, name, type, file, lines, and a code snippet.

## REST API

All routes are under the backend's `/api` (the frontend proxies `/api/*`). Interactive documentation is at `http://localhost:8000/docs`.

**Conventions**

- Authentication: the `aegis_session` cookie. Without it → `401`.
- Ownership: `/api/repos/{repo_id}/…` returns `404` unless you own the repo.
- CSRF: `POST`/`PUT`/`PATCH`/`DELETE` need `X-Requested-With: aegis`, otherwise `403`.
- Errors: `{"detail": "message"}`.

### Auth

| Method | Path | Description |
|---|---|---|
| GET | `/api/auth/login` | Redirect to GitHub (sets the `state` cookie) |
| GET | `/api/auth/callback?code&state` | Completes sign-in, sets the session cookie, redirects to `/dashboard` |
| GET | `/api/auth/me` | `{"authenticated": true, "user": {...}}` or `{"authenticated": false}` |
| POST | `/api/auth/logout` | Revokes all sessions, forgets the GitHub token |
| POST | `/api/store-token` | `{"access_token", "scope", "token_type"}`; must be your GitHub account |

### Repositories

| Method | Path | Description |
|---|---|---|
| GET | `/api/repos/available?q=` | Your GitHub repos (up to 500), each with `imported: bool` |
| GET | `/api/repos/imported` | Your repos, each with `latest_analysis` (status, stage, severity counts), in one query batch |
| POST | `/api/repos/import` | `{"full_name": "owner/name"}` → `{"repo_id", "analysis_id"}`. 400 for an invalid name, 404 if not accessible, 413 if too large |
| GET | `/api/repos/{id}` | Details and the last 50 analyses |
| DELETE | `/api/repos/{id}` | Deletes analyses, findings, PRs, snapshots, graph, vectors, cache and workspace. 409 while an analysis is running |
| GET | `/api/repos/{id}/status` | Latest analysis |
| GET | `/api/repos/{id}/analysis` | History (list) |
| GET | `/api/repos/{id}/analyses/{aid}` | One analysis with `summary` and `findings` |
| GET | `/api/repos/{id}/findings?analysis_id=` | Findings of the latest completed scan (or the given one), sorted by severity |
| POST | `/api/repos/{id}/analyze` | Queue a full scan → `{"analysis_id"}` (returns the active one if already queued) |

### Pull requests

| Method | Path | Description |
|---|---|---|
| GET | `/api/repos/{id}/pulls?state=open\|closed\|all` | PRs from GitHub, each with its latest Aegis review |
| POST | `/api/repos/{id}/pr/{n}/analyze` | Queue a PR review |
| GET | `/api/repos/{id}/pr/{n}/analysis` | Latest review with summary and findings |
| POST | `/api/repos/{id}/pr/{n}/comment` | `{"analysis_id"?}` → posts the review on GitHub, returns `html_url` |

### Graph, code and search

| Method | Path | Description |
|---|---|---|
| GET | `/api/repos/{id}/graph?include_functions=true` | `{nodes, edges, source}`; `source` is `neo4j` or `snapshots` |
| GET | `/api/repos/{id}/blast-radius/{node_id}?direction=downstream\|upstream&depth=1..8` | `{affected_nodes: [{…, distance}]}` |
| GET | `/api/repos/{id}/attack-paths` | `{paths: [{source, sink, path, severity, authenticated, label}]}` |
| GET | `/api/repos/{id}/files` | Analysed files with entity counts |
| GET | `/api/repos/{id}/file?path=` | `{content, language, entities}`; 404 on traversal, 413 too large, 415 binary |
| GET | `/api/repos/{id}/search?q=&limit=` | `{results: [{score, name, type, file_path, line_start, snippet}], provider}`; 503 without Qdrant |

### WebSocket and health

| Path | Description |
|---|---|
| `WS /api/ws/analysis/{id}` | Live events (see [chapter 5](05-jobs-and-realtime.md)). Close codes: `1008` bad origin, `4403` not yours / not signed in |
| `GET /health` | `{"status": "ok", "services": {neo4j, qdrant, redis, ai_reasoning, embedded_worker}}` |

## Example: one finding as JSON

```json
{
  "id": 341,
  "title": "Unauthenticated `POST /exec` reaches command execution",
  "description": "The route `POST /exec` (api/server.py:31) has no detected authentication (no authentication check detected) yet its call graph reaches: command execution via `subprocess.run` (api/server.py:18). Shortest chain: POST /exec → execute → run_cmd → subprocess.run.",
  "severity": "critical",
  "type": "attack_path",
  "source": "rules",
  "file_path": "api/server.py",
  "line_start": 31,
  "recommendation": "Require authentication/authorization on this route (or the shared handler), and validate input before it reaches the sink."
}
```

Next: [8. Frontend](08-frontend.md)
