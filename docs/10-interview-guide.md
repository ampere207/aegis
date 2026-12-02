# 10. Interview Guide

Everything here matches the current code. When a question goes deep, the chapter references tell you where to look.

## Pitches

### 30 seconds
> "Aegis is an architectural security reviewer for codebases. You sign in with GitHub and import a repo; a worker clones it, parses Python, JavaScript/TypeScript and Go with Tree-sitter, and extracts HTTP routes with their authentication, database calls, shell commands and secrets. It links them into a call graph in Neo4j, finds routes that can reach dangerous operations (for example a public endpoint whose helper runs `subprocess.run`), and then has Gemini reason over a compact summary of that graph. For pull requests, it compares the graph before and after the change and reports only new risk, such as authentication removed from a route."

### 2 minutes (add these)
- **Two layers:** deterministic graph rules that always run and are reproducible, plus LLM reasoning for architectural insight, validated against a schema and hardened against prompt injection.
- **Production-shaped backend:** a durable job queue in Postgres using `FOR UPDATE SKIP LOCKED`, heartbeats and automatic crash recovery; separate scalable workers; progress fanned out to any API instance over Redis pub/sub and authenticated WebSockets; incremental re-scans from content-hashed snapshots.
- **Security of the tool itself:** ownership checks against IDOR, OAuth `state`, revocable sessions, encrypted tokens, CSRF protection, and a hardened clone of untrusted repos (token never in argv or on disk, https only, no hooks, no symlinks).
- **Tested:** 43 tests, including an intentionally vulnerable multi-language sample app, run against real Postgres, Redis, Neo4j and Qdrant.

## Walk me through what happens when I click Import

1. The frontend sends `POST /api/repos/import {"full_name"}` with the CSRF header and session cookie.
2. The API authenticates the cookie, validates the name, **re-fetches the metadata from GitHub** with the user's decrypted token (never trusting a client-supplied URL), rejects oversized repos, and upserts the repository row.
3. It inserts an `analyses` row with status `PENDING` (deduplicated) and publishes `queued`. Response time is milliseconds.
4. A worker claims the row with `SKIP LOCKED`, marks it `RUNNING`, and starts heart-beating.
5. It clones with the token in a scoped HTTP header passed through environment variables.
6. The pipeline walks files (skipping vendored code and symlinks), reuses snapshots for unchanged files, and parses and extracts the rest.
7. It builds the call graph in memory, writes it to Neo4j, computes attack paths and rule findings, embeds entities into Qdrant, and runs the LLM over a ranked summary.
8. It persists the findings and summary, marks the job `COMPLETED`, invalidates the cache, and publishes `completed`. Redis delivers that to whichever API instance holds the user's WebSocket, and the UI reloads.

## Likely questions, with strong answers

### Concept and design

**Why not just send the code to an LLM?**
Repositories don't fit in a context window, it's expensive, and the output drifts toward generic advice. A structured summary (routes with auth, reachability chains, ranked sinks) fits a budget and focuses the model on architecture. The deterministic layer also gives reproducible findings that don't depend on the model at all.

**Why Tree-sitter?**
One API for many languages, fast, tolerant of syntax errors, and it never executes code, which matters because the input is untrusted.

**Why Neo4j? Couldn't Postgres do this?**
Postgres could, with recursive CTEs, but variable-length traversals and `shortestPath` are native and readable in Cypher, and blast radius and attack paths are exactly those queries. Note that the rules engine computes paths in Python on the in-memory graph, so findings don't depend on Neo4j; Neo4j serves interactive exploration.

**Why four datastores?**
Each does one job well: Postgres is the system of record and the queue; Neo4j does traversals; Qdrant does vector search; Redis does expiring cache and pub/sub. Only Postgres is required, and the others degrade gracefully.

**How do you decide if a route requires authentication?**
In priority order: explicit opt-outs (`@Public`, `AllowAny`), explicit evidence attached to the route (decorators, `Depends(get_current_user)`, middleware arguments, NestJS guards, router-level dependencies, `app.use(auth)` earlier on the same router, Go middleware and groups), file-level hooks (Flask `before_request`), then auth-looking calls inside the handler. Otherwise, no auth. It's name-based, which is a known limit.

**How is the call graph built?**
Three passes: containment (sinks attach to the innermost enclosing function or route), route to handler, and function to function by resolving callee names: prefer the same class for `self.`/`this.`, then the same file, else a global match only if there are at most 3 candidates. Method calls on other objects only resolve to methods or matching module files, and only unambiguously. Otherwise `cursor.execute` would link to a handler named `execute` and invent attack paths; there's a regression test for that.

**How are attack paths and severities computed?**
BFS from each route over `CALLS` edges, up to 12 hops, keeping parent pointers to rebuild the shortest chain. Severity depends on the sink and the route's auth: a public route reaching command execution is critical; reaching a dynamically built query is high; authenticated routes are downgraded, except for dynamic queries, since any logged-in user could inject.

**What's "inconsistent access control"?**
The same write or dangerous sink is reachable from both an authenticated and a public route. Authorization was enforced per route instead of at the shared function or data layer, so the public route bypasses it. It's a common real-world privilege-escalation pattern, and a good example of something only a graph view can catch.

**How does PR review work, and why is it separate from full scans?**
Different question, different input. It loads the last scan's per-file snapshots as the base, re-extracts the changed files at the PR head through the GitHub contents API, builds both graphs and diffs them: entities added, removed and modified; routes whose auth flipped (true → false is critical); attack paths that exist only at head; and rule findings that are new and touch the change. The LLM then reviews that delta plus prioritized hunks. Pre-existing issues aren't repeated, which keeps reviews actionable.

**How do you get reliable JSON from the LLM?**
Low temperature, an explicit schema, tolerant extraction (fenced, embedded or wrapped JSON), Pydantic validation with normalization, and one corrective retry with the parse error fed back, all modelled as a LangGraph loop. If it still fails, there are no AI findings rather than broken data.

**How do you handle prompt injection?**
The repository and PR text are attacker-controlled. They're fenced in `<untrusted_repository_data>` tags that can't be closed early, the system prompt forbids following instructions inside them and asks the model to report attempts, identifiers are sanitized, and output is schema-validated. Crucially, the rule findings are computed independently, so a manipulated model can't suppress them. It reduces the risk; it doesn't eliminate it.

### Systems

**How does the job queue work? Why not Celery?**
The `analyses` table *is* the queue. Workers claim with `SELECT … FOR UPDATE SKIP LOCKED`, so each job goes to exactly one worker with no extra broker. Heartbeats every 15 s; a sweep every 30 s re-queues `RUNNING` jobs whose heartbeat is older than 180 s, up to 3 attempts. The job's state, progress and history all live in one place. Celery would add a broker and a second source of truth for a low-throughput workload.

**What happens if the server dies mid-analysis?**
The job's heartbeat stops, the next sweep sets it back to `PENDING`, and any worker retries it. After 3 attempts it's marked `FAILED` with a reason. Deterministic errors aren't retried.

**What breaks with two API instances? (A classic question; the answer used to be "WebSockets".)**
Nothing now. Workers publish progress to Redis channel `aegis:analysis:<repo>`; each API instance pattern-subscribes and forwards to its own sockets. No sticky sessions needed. The job queue is in Postgres, so workers scale independently too.

**How do you keep re-scans fast?**
Per-file snapshots keyed by SHA-256 and the extractor version. Unchanged files skip parsing; the graph, rules and LLM still run on the full result, so findings stay complete. Bumping `EXTRACTOR_VERSION` invalidates the cache when extraction logic changes.

**How are schema changes handled?**
`upgrade_schema()` runs at startup: `create_all`, plus idempotent `ADD COLUMN IF NOT EXISTS`/`CREATE INDEX IF NOT EXISTS`, serialized with a Postgres advisory lock. Alembic calls the same function. A database created by the older version was tested to upgrade in place: old plaintext tokens still work and get encrypted on first use.

**Why is parsing in a thread?**
It's CPU-bound. Running it on the event loop would freeze heartbeats, events and, with the embedded worker, API requests.

### Security of Aegis itself

**How do you prevent one user seeing another's data?**
Every repo-scoped route depends on `owned_repo`, which returns 404 unless `repo.user_id` is the caller (404 so IDs can't be probed). The WebSocket performs the same check. Repos are unique per user, not globally. The tests check every route with a second user.

**How are sessions secured and revoked?**
An HS256 JWT signed with `SECRET_KEY` (separate from the GitHub secret, and required in production), in an `HttpOnly`, `SameSite=Lax`, `Secure`-in-production cookie. Each token carries a session version; logout increments the user's version, revoking every session immediately, and deletes the GitHub token.

**What is the OAuth `state` for?**
It prevents login CSRF, where an attacker gets your browser to finish *their* OAuth flow so you act inside their account. A random value is stored in a short-lived `HttpOnly` cookie and compared in constant time on callback.

**How do you store GitHub tokens?**
Fernet-encrypted at rest, with a key from `TOKEN_ENCRYPTION_KEY` or derived from `SECRET_KEY`; legacy plaintext rows are re-encrypted on first read. For git, the token goes into a `GIT_CONFIG_*` environment variable as an extra header scoped to github.com: never in argv (`ps`), never in `.git/config`, and scrubbed from error messages.

**What risks come from cloning untrusted repos, and what did you do?**
SSRF via clone URLs (only `owner/name` is accepted and validated, and the URL is built server-side), exotic protocols (https only), hooks and submodules (disabled), symlinks to server files (disabled in git and skipped by the walker), path traversal in the file viewer (resolved and confined), resource exhaustion (size, file-count and timeout limits), and code execution (never: parse only). Remaining gap: containers run as root, so production workers should be sandboxed.

**CSRF?**
`SameSite=Lax` plus a required `X-Requested-With: aegis` header on state-changing requests and an `Origin` check; the WebSocket checks `Origin` to stop cross-site WebSocket hijacking.

## Trade-offs to discuss openly

| Decision | Benefit | Cost |
|---|---|---|
| Call-graph reachability instead of taint tracking | Fast, works across 4 languages, explainable chains | Over-approximates: "can reach" isn't "data flows to"; false positives are possible |
| Name-based call resolution | Simple, language-agnostic | Misses dynamic dispatch, callbacks and DI-injected services; ambiguous names are skipped (false negatives) |
| Name-based auth detection | Covers common frameworks out of the box | Custom auth schemes can show as "no authentication" |
| Postgres as the queue | No extra infrastructure; job state and history in one place | Polling (mitigated by a wake signal); not built for very high throughput |
| Graph in Python first, then Neo4j | Rules don't depend on Neo4j; easy to test | The graph is held in memory per scan (fine at the 5000-file cap) |
| LLM sees a summary, not code | Fits budgets, focused output | The model can't confirm details the summary omits |
| One LLM call per scan | Predictable cost | Less depth than a multi-step agent that queries the graph |

## Limitations (say these before you're asked)

- Reachability is not data flow, so some paths aren't exploitable in practice.
- Auth and call resolution are heuristic.
- Languages: Python, JS/TS, Go only; Django and Spring routing aren't modelled.
- PR reviews compare against the last full scan of the default branch, and re-extract at most 40 files.
- Workers run as root inside containers; there's no rate limiting.

## What I'd build next

1. **Taint tracking** from request parameters to sinks, to cut false positives.
2. A **GitHub App with webhooks**, so PRs are reviewed automatically, with check runs instead of comments.
3. **Sandboxed workers** (gVisor or Firecracker) and per-user rate limits.
4. **Agentic LLM steps** that query Neo4j on demand (tool use) instead of one fixed summary.
5. **SARIF export** for CI and code-scanning integration; more languages and frameworks.
6. **Evaluation:** a labelled set of vulnerable repos, tracking precision and recall per release.

## Numbers worth remembering

| Thing | Value |
|---|---|
| Languages | Python, JavaScript, TypeScript/TSX, Go |
| Entity types | 10 (route, function, class, database op, sensitive op, outbound call, control, weakness, secret, logic block) |
| Edge types | `CALLS`, `USES` (+ `CONTAINS` from the Repository node in Neo4j) |
| Attack-path search | BFS, up to 12 hops |
| Blast radius depth | 1–8 (UI uses 6) |
| LLM context budget | 60,000 characters; one retry |
| Heartbeat / stale / attempts | 15 s / 180 s / 3 |
| File limits | 512 KB per file, 5000 files, 500 MB per repo |
| PR re-extraction | Up to 40 changed files |
| Local embedding size | 384 dimensions |
| Session lifetime | 7 days, revocable |
| Tests | 43 (unit + integration) |

## Glossary for quick revision

**SAST:** static application security testing. **Sink:** a dangerous operation. **Source / entry point:** where untrusted input arrives. **Attack path:** a route → sink chain. **Blast radius:** what a compromised component can reach. **Trust boundary:** where trust level changes. **Privilege propagation:** low privilege reaching high-privilege operations. **IDOR:** accessing others' objects by changing an id. **CSRF:** a forged cross-site request using your cookies. **Login CSRF:** being logged into the attacker's account. **CSWSH:** cross-site WebSocket hijacking. **SSRF:** making the server request attacker-chosen URLs. **Fernet:** authenticated symmetric encryption. **`SKIP LOCKED`:** skip rows locked by other transactions. **Embedding:** a vector representing meaning. **Prompt injection:** instructions hidden in data the model reads.

Back to the [start](README.md).
