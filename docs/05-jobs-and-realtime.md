# 5. Jobs and Real-Time Progress

An analysis can take minutes, so it must never run inside an HTTP request. This chapter covers how work is queued, executed, recovered after crashes, and reported live to the browser.

## Why not FastAPI's `BackgroundTasks`?

The first version used `BackgroundTasks` and `asyncio.create_task`. That has three problems:

1. **Not durable.** Restart the server and in-flight work is silently lost.
2. **Not scalable.** Work runs in the API process, competing with requests, and can't be spread across machines.
3. **Not observable.** Nothing records that a job died.

The fix is a **durable queue** with independent workers. Rather than adding a broker such as RabbitMQ or Celery, Aegis uses the table it already has.

## The queue is the `analyses` table

Every analysis is a row in `analyses`. Its `status` column is the job state:

```mermaid
stateDiagram-v2
    [*] --> PENDING: enqueue_analysis()
    PENDING --> RUNNING: a worker claims it
    RUNNING --> COMPLETED: success
    RUNNING --> FAILED: an error was raised
    RUNNING --> PENDING: worker died (stale heartbeat), attempts left
    RUNNING --> FAILED: worker died too many times
```

Columns that support this: `attempts`, `started_at`, `heartbeat_at`, `completed_at`, `stage`, `progress`, `error_message`, `pr_number`, `summary`.

### Enqueueing (`services/jobs.py`)

`enqueue_analysis(session, repo, user_id, type, pr_number)`:

1. If an equivalent job is already `PENDING` or `RUNNING` (a full scan for this repo, or a review of the same PR), it returns that job instead. Double-clicking **Scan** doesn't queue two scans.
2. Otherwise it inserts a `PENDING` row. For full scans, `parent_id` points to the last completed scan.
3. It publishes a `queued` event and wakes the embedded worker so the job starts immediately.

### Claiming a job (`worker.claim_next_job`)

```sql
SELECT * FROM analyses
WHERE status = 'PENDING'
ORDER BY created_at, id
LIMIT 1
FOR UPDATE SKIP LOCKED;
-- then in the same transaction:
UPDATE analyses SET status = 'RUNNING', attempts = attempts + 1,
       started_at = now(), heartbeat_at = now() WHERE id = :id;
```

`FOR UPDATE` locks the chosen row. `SKIP LOCKED` makes other workers skip rows that are already locked instead of waiting. So **any number of workers can poll at once and each job is claimed exactly once**, with no extra infrastructure. This is the standard "Postgres as a queue" pattern.

### Running a job (`worker.JobRunner`)

1. Load the analysis and repository, and decrypt the user's GitHub token.
2. Start a **heartbeat** task that updates `heartbeat_at` every 15 seconds.
3. Full scan: sync the repo (clone or fetch), then run the pipeline. PR review: run the PR analyzer.
4. Persist findings and the summary, set status `COMPLETED`, invalidate cached graph responses, publish `completed` with up to 200 findings.
5. On an exception: set status `FAILED` with the error message, and publish `failed`.
6. Always stop the heartbeat.

Errors such as "repository not found" are **not retried**; retrying won't help and would loop forever.

### Crash recovery (`worker.recover_stale_jobs`)

If a worker process is killed mid-job, its row stays `RUNNING` and its heartbeat stops. Every 30 seconds one worker sweeps for `RUNNING` rows whose heartbeat is older than `JOB_STALE_SECONDS` (180 s):

- fewer than `JOB_MAX_ATTEMPTS` (3) attempts → back to `PENDING`, so another worker retries it;
- otherwise → `FAILED` with "Worker stopped responding too many times".

The sweep also uses `SKIP LOCKED`, so two sweepers never fight over the same rows.

### The worker loop (`worker.Worker`)

Each of `WORKER_CONCURRENCY` loops repeatedly: (loop 0 only) sweep stale jobs → claim a job → run it, or if none are pending, sleep until woken or `WORKER_POLL_SECONDS` (2 s) passes. Running the worker:

| Mode | How | When |
|---|---|---|
| Embedded | `EMBEDDED_WORKER=true` (default): started inside the API's lifespan | Local development; one process |
| Standalone | `python -m app.worker` (the `worker` service in Compose) | Production-like; scale with `--scale worker=N` |

The standalone worker handles `SIGTERM` (stops claiming, cancels cleanly, closes connections), so container restarts are graceful. If a job is interrupted anyway, crash recovery re-queues it.

## Real-time progress

### Event shape

Workers report progress through `JobRunner.progress(stage, message, pct)`, which writes `stage`/`progress` to the analysis row (so polling clients and late joiners see it) and publishes an event:

```json
{
  "type": "progress",
  "stage": "graph",
  "message": "Built security graph: 51 entities, 29 edges",
  "progress": 45,
  "analysis_id": 12,
  "analysis_type": "FULL",
  "pr_number": null,
  "repo_id": 3
}
```

`type` is `progress`, `completed` (which adds `findings`, `impacted_files` and `summary`), `failed`, or `snapshot` (sent on connect). The UI uses `analysis_type` to route PR events to the PR workspace and scan events to the progress bar.

### From a worker to a browser

```mermaid
sequenceDiagram
    participant W as Worker (any process)
    participant R as Redis
    participant A1 as API instance 1
    participant A2 as API instance 2
    participant B as Browser (connected to A2)

    B->>A2: WebSocket /api/ws/analysis/3 (cookie)
    A2-->>B: snapshot of in-flight jobs
    W->>R: PUBLISH aegis:analysis:3 {event}
    R-->>A1: (subscribed to aegis:analysis:*)
    R-->>A2: (subscribed to aegis:analysis:*)
    A1->>A1: no local sockets for repo 3
    A2-->>B: forward event
```

- `services/events.publish(repo_id, msg)` publishes to the Redis channel `aegis:analysis:<repo_id>`. If Redis isn't available, it delivers directly to sockets in the current process (enough for the embedded worker).
- Each API instance runs an `EventListener` that pattern-subscribes to `aegis:analysis:*` and forwards each message to its own local WebSockets (`ConnectionManager`). It reconnects automatically if Redis drops.
- Workers and browsers never need to be on the same machine, and the API can be scaled horizontally without sticky sessions.

### The WebSocket endpoint (`api/ws.py`)

On connect it:

1. checks the `Origin` header against the allowed origins (otherwise closes with code `1008`). This blocks **cross-site WebSocket hijacking**, where a malicious page opens a socket using your cookie;
2. reads the session cookie and verifies that the repository belongs to you (otherwise closes with code `4403`);
3. accepts, registers the socket, and sends a `snapshot` event for every pending or running job of that repo.

The frontend hook `useAnalysisSocket` reconnects with exponential backoff (1 s, 2 s, 4 s, … up to 15 s), but doesn't retry after `4403` or `1008`.

## Caching

`core/cache.py` caches the graph, blast-radius and attack-path responses in Redis:

- Keys look like `aegis:cache:repo:<id>:<namespace>:<sha256 of the arguments>`. They use SHA-256 rather than Python's `hash()`, which differs between processes, so every instance shares the same keys.
- Entries expire after 30 minutes, and all of a repo's keys are deleted when a new analysis completes or the repo is deleted.
- Cache failures are logged and ignored; the value is just computed again.

## Concurrency notes

- **Parsing is CPU-bound**, so the pipeline runs it in a thread to keep the event loop free for heartbeats and events.
- **Git and the Neo4j/Qdrant writes are I/O**, so they run asynchronously or in threads.
- With `WORKER_CONCURRENCY=1` (the default), each worker process runs one job at a time. This keeps LLM spend predictable; scale out with more workers.

Next: [6. Security model](06-security.md)
