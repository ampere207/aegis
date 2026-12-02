# 6. Security Model

Aegis holds source code and GitHub tokens with `repo` scope (read access to private repositories). It also processes attacker-controlled input: the repositories themselves. This chapter lists each threat and the specific control that handles it.

## Threat model at a glance

| Asset | Threat | Control |
|---|---|---|
| User accounts | Session theft or forgery, login CSRF | Signed `HttpOnly` cookies, OAuth `state`, revocable sessions |
| Other users' data | IDOR (changing an id in a URL) | Ownership check on every repo-scoped route and on the WebSocket |
| GitHub tokens | Database leak, log leak, process listing | Fernet encryption at rest; never in argv, logs or `.git/config` |
| The server | Malicious repository contents | Never executes code; ignores symlinks; hardened git; size limits |
| The AI reviewer | Prompt injection from repo or PR text | Untrusted-data fencing, sanitization, schema validation |
| Users' browsers | CSRF, cross-site WebSocket hijacking, clickjacking | Custom header + Origin checks, WebSocket Origin check, security headers |

## Authentication

### GitHub OAuth with `state`

`GET /api/auth/login` generates a random `state`, stores it in a 10-minute `HttpOnly` cookie, and redirects to GitHub. On `GET /api/auth/callback`, the `state` in the URL must equal the cookie value, compared in **constant time** (`hmac.compare_digest`).

**Why:** without `state`, an attacker can make your browser complete *their* OAuth flow (**login CSRF**). You end up signed in as the attacker, and anything you import goes to their account.

The code-for-token exchange happens server-side with the client secret; the browser never sees the GitHub token. Errors redirect to the landing page with `?auth_error=…`, which shows a friendly message instead of raw JSON.

### Sessions

- The session cookie `aegis_session` is a JWT (HS256) containing `user_id`, `sv` (session version), `iat` and `exp` (7 days).
- It's signed with **`SECRET_KEY`**, which is separate from the GitHub client secret. In production (`APP_ENV=production`) the app refuses to start without a `SECRET_KEY` of at least 32 characters. In development it falls back to the old behaviour, so existing sessions keep working.
- Cookie flags: `HttpOnly` (JavaScript can't read it, so XSS can't steal it), `SameSite=Lax` (not sent on cross-site POSTs), and `Secure` in production (HTTPS only).

### Revocation

JWTs are normally valid until they expire. Aegis adds a **session version** per user: every token carries `sv`, and `current_user` rejects tokens whose `sv` doesn't match the user's `session_version`. `POST /api/auth/logout` increments the version, which **revokes every session of that user on every device**, and deletes the stored GitHub token.

## Authorization: no IDOR

Every per-repository route depends on `owned_repo` (`api/deps.py`):

```python
repo = await session.get(Repository, repo_id)
if repo is None or repo.user_id != user.id:
    raise HTTPException(404)
```

- It returns **404, not 403**, so attackers can't tell "exists but not yours" from "doesn't exist" (no ID enumeration).
- It covers details, status, history, findings, graph, blast radius, attack paths, files, file content, search, PRs, comments and delete. The WebSocket does the same check itself.
- Analyses requested by ID are also checked to belong to that repository.
- Repositories are unique **per user** (`user_id, full_name`), so two people can import the same repo without seeing each other's data.

The tests check that a second user gets 404 on all of these.

## CSRF protection

Cookies are sent automatically, so a malicious site could try to make your browser POST to Aegis. There are two layers:

1. `SameSite=Lax` cookies aren't sent on cross-site POSTs.
2. The security middleware requires `X-Requested-With: aegis` on every `POST`/`PUT`/`PATCH`/`DELETE` to `/api/*`, and rejects requests with a foreign `Origin`. HTML forms can't set custom headers, and cross-origin `fetch` with a custom header triggers a CORS preflight that only the frontend origin passes.

The frontend's API client (`lib/api.ts`) adds the header to every request.

## Secrets at rest

GitHub tokens are encrypted with **Fernet** (AES-128-CBC + HMAC-SHA256) before being stored, as `enc:v1:<ciphertext>`.

- The key is `TOKEN_ENCRYPTION_KEY` if set, otherwise derived from `SECRET_KEY` with SHA-256.
- Rows written by older versions in plaintext are still readable, and are **re-encrypted the first time they're used**.
- Each user has one active token; signing in again replaces it.
- `POST /api/store-token` (to use a personal access token instead) checks with GitHub that the token belongs to the same account as the signed-in user.

## Handling untrusted repositories

Cloning and analysing a stranger's repository is risky. The controls (`services/git_service.py`, `pipeline.py`):

| Risk | Control |
|---|---|
| A client supplies a malicious clone URL (`file:///etc`, internal hosts: SSRF) | The import accepts only `owner/name`, validates it with a strict regex (no `..`), re-fetches canonical metadata from GitHub, and always clones `https://github.com/<owner>/<name>.git` |
| Token leakage | Passed through `GIT_CONFIG_*` environment variables as an `http.extraHeader` **scoped to `https://github.com/`**: not in the command line (invisible to `ps`), not written to `.git/config`, and scrubbed from error messages |
| Exotic transports | `GIT_ALLOW_PROTOCOL=https`, `protocol.file.allow=never`, `GIT_TERMINAL_PROMPT=0` |
| Hooks, submodules, LFS | `core.hooksPath=/dev/null`, `--no-recurse-submodules`, `GIT_LFS_SKIP_SMUDGE=1` |
| Huge repositories | Size checked via the GitHub API before cloning, measured again after checkout; per-file and file-count limits; clone timeout |
| Symlinks to server files | `core.symlinks=false`; the file walker skips symlinks and anything resolving outside the workspace |
| Path traversal in the code viewer | `safe_repo_file()` resolves the path and refuses anything outside the workspace, inside `.git`, or a symlink |
| Code execution | Aegis only **parses** with Tree-sitter; it never imports, builds or runs repository code |

## Prompt injection

Covered in [chapter 3](03-analysis-engine.md#defending-against-prompt-injection): repository and PR content is fenced in `<untrusted_repository_data>` tags that can't be closed early, the model is told never to follow instructions inside them, identifiers are sanitized, and output must match a strict schema. The deterministic rules don't depend on the AI at all, so a manipulated model can't hide what the rules found.

## Graph database safety

Cypher can't take relationship types or path lengths as parameters, so they're the only values ever placed into query strings, and both are controlled:

- relationship types come from a fixed allow-list (`CALLS`, `USES`); anything else raises an error;
- path depth is converted to an integer and clamped to 1–8;
- every other value is a bound parameter.

## HTTP hardening

- `TrustedHostMiddleware` with an explicit `ALLOWED_HOSTS` list (`*` is rejected in production), which blocks Host-header attacks.
- CORS allows only `FRONTEND_ORIGIN`, with a minimal set of methods and headers.
- Response headers: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Cache-Control: no-store` on API responses, and HSTS in production.

## Known gaps (be honest about these)

- Containers run as **root**. Analysing untrusted repositories in production should happen in isolated, unprivileged workers (separate network, read-only filesystem, gVisor or Firecracker).
- No rate limiting on the API or on analysis requests.
- Auth detection is name-based; a custom auth scheme with unusual names can be reported as "no authentication detected" (a false positive, but not a security hole in Aegis itself).
- No audit log of who triggered which analysis, beyond `user_id` on each analysis.

Next: [7. Data model and API](07-data-model-and-api.md)
