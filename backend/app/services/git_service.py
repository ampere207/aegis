"""Clone and refresh repositories into the persistent workspace.

Security properties:
  * The clone URL is always built from a validated `owner/name`, never from user input.
  * The GitHub token is passed through GIT_CONFIG_* environment variables as an HTTP header scoped
    to https://github.com/, so it never appears in argv, in the process list or in `.git/config`.
  * Only the https protocol is allowed, prompts are disabled, LFS smudging is skipped, submodules are
    not fetched, and the checkout is size-limited.
"""
import asyncio
import base64
import logging
import os
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Optional

from ..core.config import settings
from .github_client import valid_full_name

logger = logging.getLogger(__name__)


class GitSyncError(Exception):
    pass


def workspace_path(repo_id: int) -> Path:
    return Path(settings.REPOS_STORAGE_PATH) / "repos" / str(int(repo_id))


def _git_env(token: Optional[str]) -> dict:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ALLOW_PROTOCOL": "https",
        "GIT_LFS_SKIP_SMUDGE": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    configs = [("core.hooksPath", "/dev/null"), ("protocol.file.allow", "never"), ("core.symlinks", "false")]
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        configs.append(("http.https://github.com/.extraheader", f"AUTHORIZATION: basic {basic}"))
    env["GIT_CONFIG_COUNT"] = str(len(configs))
    for i, (k, v) in enumerate(configs):
        env[f"GIT_CONFIG_KEY_{i}"] = k
        env[f"GIT_CONFIG_VALUE_{i}"] = v
    return env


def _run(args: list, cwd: Optional[Path], token: Optional[str], timeout: int) -> str:
    try:
        result = subprocess.run(args, cwd=cwd, env=_git_env(token), capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise GitSyncError(f"git timed out after {timeout}s")
    if result.returncode != 0:
        err = result.stderr.decode("utf-8", "replace")
        if token:
            err = err.replace(token, "***")
        raise GitSyncError(f"git {args[1]} failed: {err.strip()[:500]}")
    return result.stdout.decode("utf-8", "replace").strip()


def _dir_size(path: Path, limit: int) -> int:
    total = 0
    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d != ".git"]
        for f in files:
            fp = os.path.join(root, f)
            if os.path.islink(fp):
                continue
            try:
                total += os.path.getsize(fp)
            except OSError:
                continue
            if total > limit:
                return total
    return total


def _sync(repo_id: int, full_name: str, branch: Optional[str], token: Optional[str]) -> str:
    if not valid_full_name(full_name):
        raise GitSyncError(f"Invalid repository name: {full_name!r}")
    url = f"https://github.com/{full_name}.git"
    dest = workspace_path(repo_id)
    timeout = settings.CLONE_TIMEOUT_SECONDS
    limit = settings.MAX_REPO_SIZE_MB * 1024 * 1024
    dest.parent.mkdir(parents=True, exist_ok=True)

    if (dest / ".git").is_dir():
        ref = branch or "HEAD"
        _run(["git", "fetch", "--depth", "1", "--no-tags", "--no-recurse-submodules", url, ref], dest, token, timeout)
        _run(["git", "reset", "--hard", "FETCH_HEAD"], dest, token, 60)
        _run(["git", "clean", "-fdx", "-q"], dest, token, 60)
    else:
        tmp = dest.parent / f".tmp-{repo_id}-{uuid.uuid4().hex[:8]}"
        args = ["git", "clone", "--depth", "1", "--single-branch", "--no-tags", "--no-recurse-submodules"]
        if branch:
            args += ["--branch", branch]
        try:
            _run(args + [url, str(tmp)], None, token, timeout)
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
            tmp.rename(dest)
        finally:
            if tmp.exists():
                shutil.rmtree(tmp, ignore_errors=True)

    if _dir_size(dest, limit) > limit:
        shutil.rmtree(dest, ignore_errors=True)
        raise GitSyncError(f"Repository exceeds the {settings.MAX_REPO_SIZE_MB} MB limit")
    return _run(["git", "rev-parse", "HEAD"], dest, None, 30)


async def sync_repository(repo_id: int, full_name: str, branch: Optional[str], token: Optional[str]) -> str:
    """Clone or fast-refresh the repository; returns the checked-out commit SHA."""
    return await asyncio.to_thread(_sync, repo_id, full_name, branch, token)


def remove_workspace(repo_id: int) -> None:
    shutil.rmtree(workspace_path(repo_id), ignore_errors=True)


def safe_repo_file(repo_id: int, rel_path: str) -> Optional[Path]:
    """Resolve a user-supplied path inside the workspace, refusing traversal and symlink escapes."""
    root = workspace_path(repo_id).resolve()
    if not rel_path or "\x00" in rel_path:
        return None
    candidate = (root / rel_path.lstrip("/")).resolve()
    if root not in candidate.parents or ".git" in candidate.relative_to(root).parts:
        return None
    if not candidate.is_file():
        return None
    return candidate
