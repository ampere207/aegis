# 4. Pull-Request Review (Graph Delta)

A full scan answers *"how secure is this system?"*. A PR review answers a different question: *"does this change make it worse?"*. Reviewers need the second answer at review time, and they need it without the noise of every pre-existing issue. Code: `backend/app/intelligence/pr_analyzer.py`.

## The idea in one sentence

Build the security graph **as it was** (from the last full scan) and **as it would be** after the PR, and report only the differences.

```mermaid
flowchart LR
    S[(Snapshots from last full scan)] --> Base[Base graph]
    S --> Merge
    GH[Changed files at PR head commit] --> X[Extract] --> Merge[Replace changed files] --> Head[Head graph]
    Base --> D{Compare}
    Head --> D
    D --> A[Auth changes]
    D --> N[New attack paths]
    D --> F[New rule findings]
    D --> E[Added / removed / modified entities]
    A & N & F & E --> L[LLM review of the change]
```

## Step by step

1. **Fetch the PR.** Metadata (title, description, author, branches, **head commit SHA**) and the unified diff, with `Accept: application/vnd.github.v3.diff`, which makes GitHub return raw diff text.
2. **Parse the diff** (`services/diff_service.py`) into files, each with a status (added, modified, deleted or renamed), hunks, and the exact added and removed line numbers.
3. **Load the baseline:** the per-file snapshots saved by the last full scan.
4. **Build the head state:** start from the baseline, then for each changed source file (up to 40) download its content **at the head commit** through GitHub's contents API and extract it. Deleted files are removed; renamed files move.
5. **Build two graphs:** base (snapshots only) and head (snapshots with changed files replaced).
6. **Compare** (`_delta`):
   - **Entities added, removed and modified** in the changed files. "Modified" means an existing entity contains an added line.
   - **Authentication changes:** routes matched by method and path in both graphs whose `auth_required` changed. **true → false creates a critical finding: "Authentication removed from `…`".**
   - **New attack paths:** route → sink pairs present in head but not in base.
   - **New rule findings:** the rules run on both graphs; a head finding is kept only if (a) its title didn't exist in base and (b) it touches the change (one of its entities was added or modified, or is one hop from one, or it's in a changed file). This is how pre-existing issues are filtered out.
7. **Impacted files:** files whose path suggests security relevance (`auth`, `middleware`, `session`, `policy`, `config`, `Dockerfile`, dependency manifests, …) **plus** files whose extracted structure actually changed.
8. **LLM review** (if enabled) with a PR-specific system prompt. The context contains the PR title and description, the structural delta, the new attack paths, the new rule findings, and diff hunks, with impacted files first and each file's share of the budget limited so one huge file can't crowd out the rest. Everything from the PR, **including its description**, is wrapped as untrusted data; a PR description is a natural place to hide a prompt-injection attempt.
9. **Persist:** upsert a `pull_requests` row, store the analysis (`analysis_type = "PR"`) with its summary and findings, and broadcast `completed`.

## Example

The tests simulate a PR on the sample app that:

- removes `user=Depends(get_current_user)` from `delete_user`, and
- adds a debug endpoint:

```python
@app.post("/debug/run")
def debug_run(cmd: str):
    return run_cmd(cmd)
```

The review reports:

- **critical:** Authentication removed from `DELETE /admin/users/{user_id}`
- **critical:** Unauthenticated `POST /debug/run` reaches command execution
- a new attack path `POST /debug/run → debug_run → run_cmd → subprocess.run`
- delta: new route `POST /debug/run` (public), and the auth change `true → false`

It does **not** re-report `POST /exec`, which was already vulnerable before the PR.

## Posting the review to GitHub

`POST /api/repos/{id}/pr/{n}/comment` renders the latest completed review as Markdown (summary, impacted files, a severity table of up to 25 findings, and the analysed commit) and posts it as a PR comment with the user's token. The UI asks for confirmation first, because the comment is visible to everyone with access to the repository.

## The diff parser, in detail

Unified diff parsing has traps. The parser handles them by **counting the lines left in each hunk**:

```diff
@@ -1,3 +1,3 @@
 create table x;
--- old comment          ← a removed line "-- old comment", NOT a file header
+-- new comment
```

A naive parser sees `--- ` and starts a new file. Aegis knows the hunk still expects lines, so the line is treated as content. It also handles:

- hunks without counts (`@@ -10 +10 @@` means one line);
- `new file mode` / `--- /dev/null` (added), `deleted file mode` / `+++ /dev/null` (deleted), and `rename from` / `rename to`;
- binary files and `\ No newline at end of file`.

## Limits

- The baseline is the **last full scan** of the default branch. If the PR's base has moved since then, a few differences may come from other merged changes. If there's no full scan at all, the baseline is empty and everything looks new; the UI says so.
- At most 40 changed source files are re-extracted, to bound GitHub API usage and time.
- Like the full scan, reachability is call-graph based, not taint tracking.

Next: [5. Jobs and real-time progress](05-jobs-and-realtime.md)
