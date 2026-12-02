# 1. Overview

## The problem

Most security scanners (SAST tools such as Semgrep or Bandit) look for **dangerous lines**: a SQL string built from user input, a call to `eval`, an MD5 hash. They are good at that, but many real breaches are not a single bad line. They are a **bad relationship between parts of a system**:

- A public endpoint calls a helper, which calls another helper, which runs a shell command. Each function looks fine on its own; the chain is the vulnerability.
- An admin endpoint is protected, but a second, public endpoint calls the same "update user" function. Authorization was enforced per route instead of where the data is changed, so it can be bypassed.
- A pull request removes `Depends(get_current_user)` from one route. The diff is one line; the impact is that an endpoint is now open to the internet.

To catch these you need to know **where requests enter, what they can reach, and where the protections are**. That is an architectural question, and Aegis is built to answer it.

## What Aegis does

Aegis builds a map of a codebase's security architecture and reasons about it:

1. **Map it.** Parse every source file and pull out the parts that matter for security (routes and whether they require login, database calls, shell commands, outbound HTTP calls, crypto usage, secrets).
2. **Connect it.** Link those parts into a call graph: which route calls which function, which function performs which database call.
3. **Trace it.** Walk the graph from every route to every dangerous operation. A route that needs no login and can reach `subprocess.run` is a critical finding.
4. **Reason about it.** Give an LLM a compact, prioritized summary of the graph (not raw code) and ask for architectural issues the rules can't express.
5. **Watch changes.** For pull requests, compare the graph before and after the change and report what got worse.

## Core vocabulary

You need these terms for every later chapter.

- **Entry point / route:** where untrusted input arrives, for example `GET /users/{id}`.
- **Authentication:** proving who the caller is (login). Aegis detects whether each route requires it.
- **Sink:** an operation that causes damage if an attacker controls it: database queries, command execution, `eval`, unsafe deserialization, deleting files.
- **Attack path:** a route-to-sink chain in the call graph. A *public* attack path starts at a route that requires no authentication.
- **Blast radius:** if one component is compromised, everything it can reach. Aegis computes it in both directions: what X can reach, and what can reach X.
- **Trust boundary:** the line between less trusted and more trusted zones. A missing check at a boundary is the classic architectural flaw.
- **Privilege propagation:** a low-privilege path reaching a high-privilege operation, for example a public route reaching a function that admin routes also use.
- **Injection:** untrusted data interpreted as code or a query. Aegis flags queries built with string interpolation (`f"SELECT ... {id}"`) and checks whether a route can reach them.

## A worked example

The repository ships an intentionally vulnerable sample app at `backend/tests/fixtures/sample_repo/`, used by the tests. In `api/server.py`:

```python
def run_cmd(cmd: str):
    return subprocess.run(cmd, shell=True)

@app.post("/exec")
def execute(cmd: str):
    return run_cmd(cmd)
```

Aegis finds:

- `POST /exec` is a route, with **no authentication detected**.
- Its handler `execute` calls `run_cmd`, which calls `subprocess.run`, a **command execution sink**.
- So there is an attack path `POST /exec → execute → run_cmd → subprocess.run`, from a public route, ending in command execution: severity **critical**.

A line-based scanner might flag `subprocess.run(shell=True)` as "risky", but could not say that it is reachable without logging in, which is what makes it critical. On the same sample, Aegis also reports SQL injection reachable from `GET /users/{user_id}`, a hardcoded secret, an MD5 hash, disabled TLS verification, and an inconsistent-access-control issue where `save_user` is reachable from both a public `PUT` route and an authenticated `PATCH` route.

## What a user does

1. **Sign in with GitHub.** Aegis asks for read access to repositories.
2. **Import a repository.** Aegis queues a full scan immediately.
3. **Watch progress live:** cloning, parsing, graph, rules, indexing, reasoning, completed.
4. **Investigate:**
   - **Findings:** filter by severity and by source (rules or AI), and jump to the code.
   - **Security graph:** an interactive map; click any node for its details and blast radius.
   - **Attack paths:** every route-to-sink chain, sorted by severity.
   - **Code:** the source with security annotations highlighted inline.
   - **Semantic search:** ask "where are shell commands built?" in plain language.
   - **History:** previous scans and their findings.
5. **Review a pull request:** pick an open PR, run a review, see only what it introduces, and optionally post the review as a PR comment.
6. **Re-scan** at any time. Unchanged files are reused, so re-scans are incremental.

## Rules versus AI

Aegis deliberately has two layers:

| | Deterministic rules | LLM reasoning (Gemini) |
|---|---|---|
| Runs | Always | Only when `GEMINI_API_KEY` is set |
| Output | Reproducible: same code, same findings | Varies; validated against a schema |
| Strengths | Reachability, exact locations, no hallucination | Explaining impact, chaining issues, spotting missing controls |
| Examples | "Unauthenticated `POST /exec` reaches command execution" | "The admin plane and public API share one data layer with no authorization at the data layer" |

The LLM receives the rule findings and is told not to repeat them, so it focuses on what rules can't express. If the AI is off or fails, the product still works.

## What Aegis is not

- **Not a taint tracker.** It proves a route *can reach* a sink through calls; it does not prove request data *flows into* that sink. That keeps it fast and language-agnostic, at the cost of some false positives (see the limits in [chapter 10](10-interview-guide.md)).
- **Not a runtime tool.** It never executes the analysed code.
- **Not a replacement for line-level SAST.** It complements it by adding the architectural view.

## Supported languages and frameworks

| Language | Frameworks recognised for routes and auth |
|---|---|
| Python | FastAPI (including `Depends`, router dependencies), Flask (including `before_request` hooks, `login_required`) |
| JavaScript / TypeScript | Express, Fastify, Hono, NestJS (controllers, guards, `@Public`), Next.js route handlers (`app/**/route.ts`) and Pages API routes |
| Go | net/http (including Go 1.22 `"GET /path"` patterns), gorilla/mux, chi, gin, echo (including router groups and `Use` middleware) |

Next: [2. Architecture](02-architecture.md)
