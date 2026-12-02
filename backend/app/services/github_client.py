"""GitHub REST API client."""
import logging
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

FULL_NAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")


class GitHubError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def valid_full_name(full_name: str) -> bool:
    return bool(FULL_NAME_RE.match(full_name or "")) and ".." not in full_name


def _repo_summary(item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": item.get("id"),
        "owner": (item.get("owner") or {}).get("login"),
        "name": item.get("name"),
        "full_name": item.get("full_name"),
        "html_url": item.get("html_url"),
        "description": item.get("description"),
        "visibility": item.get("visibility") or ("private" if item.get("private") else "public"),
        "clone_url": item.get("clone_url"),
        "default_branch": item.get("default_branch"),
        "size_kb": item.get("size"),
        "private": item.get("private"),
        "pushed_at": item.get("pushed_at"),
        "language": item.get("language"),
    }


class GitHubClient:
    BASE = "https://api.github.com"

    def __init__(self, transport: Optional[httpx.AsyncBaseTransport] = None):
        self._transport = transport

    def _client(self, timeout: float = 15.0) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.BASE, timeout=timeout, transport=self._transport)

    @staticmethod
    def _headers(token: Optional[str], accept: str = "application/vnd.github+json") -> Dict[str, str]:
        h = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "aegis-security"}
        if token:
            h["Authorization"] = f"Bearer {token}"
        return h

    async def _get(self, path: str, token: Optional[str], params: Optional[dict] = None, accept: str = "application/vnd.github+json") -> httpx.Response:
        async with self._client() as client:
            return await client.get(path, headers=self._headers(token, accept), params=params)

    # ------------------------------------------------------------- users
    async def get_user(self, access_token: str) -> Dict[str, Any]:
        r = await self._get("/user", access_token)
        if r.status_code != 200:
            raise GitHubError(r.status_code, "Could not fetch GitHub user")
        return r.json()

    async def get_primary_email(self, access_token: str) -> Optional[str]:
        r = await self._get("/user/emails", access_token)
        if r.status_code != 200:
            return None
        for e in r.json():
            if e.get("primary") and e.get("verified"):
                return e.get("email")
        return None

    # ------------------------------------------------------------- repos
    async def list_user_repos(self, access_token: str | None = None, q: str | None = None, max_pages: int = 5) -> List[dict]:
        if not access_token:
            logger.warning("No access token provided; returning empty list")
            return []
        repos: List[dict] = []
        try:
            for page in range(1, max_pages + 1):
                r = await self._get("/user/repos", access_token, params={"per_page": 100, "sort": "updated", "page": page})
                if r.status_code != 200:
                    logger.error(f"GitHub API error: {r.status_code}")
                    break
                batch = r.json()
                repos.extend(_repo_summary(i) for i in batch)
                if len(batch) < 100:
                    break
        except httpx.HTTPError as e:
            logger.error(f"Failed to list repositories: {e}")
        if q:
            ql = q.lower()
            repos = [r for r in repos if ql in (r["full_name"] or "").lower() or ql in (r["description"] or "").lower()]
        return repos

    async def get_repository(self, owner: str, repo: str, access_token: str) -> Optional[Dict[str, Any]]:
        r = await self._get(f"/repos/{quote(owner)}/{quote(repo)}", access_token)
        if r.status_code == 200:
            return _repo_summary(r.json())
        if r.status_code in (403, 404):
            return None
        raise GitHubError(r.status_code, f"GitHub returned {r.status_code} for {owner}/{repo}")

    async def get_file_content(self, owner: str, repo: str, path: str, ref: str, access_token: str, max_bytes: int = 512 * 1024) -> Optional[bytes]:
        r = await self._get(
            f"/repos/{quote(owner)}/{quote(repo)}/contents/{quote(path)}", access_token,
            params={"ref": ref}, accept="application/vnd.github.raw",
        )
        if r.status_code != 200 or len(r.content) > max_bytes:
            return None
        return r.content

    # ----------------------------------------------------- pull requests
    async def list_pull_requests(self, owner: str, repo: str, access_token: str, state: str = "open") -> List[Dict[str, Any]]:
        r = await self._get(f"/repos/{quote(owner)}/{quote(repo)}/pulls", access_token, params={"state": state, "per_page": 50, "sort": "updated", "direction": "desc"})
        if r.status_code != 200:
            raise GitHubError(r.status_code, f"Could not list pull requests ({r.status_code})")
        return [
            {
                "number": p["number"], "title": p["title"], "state": p["state"], "author": (p.get("user") or {}).get("login"),
                "html_url": p["html_url"], "head_ref": p["head"]["ref"], "base_ref": p["base"]["ref"],
                "head_sha": p["head"]["sha"], "updated_at": p.get("updated_at"), "draft": p.get("draft", False),
            }
            for p in r.json()
        ]

    async def get_pull_request(self, owner: str, repo: str, pr_number: int, access_token: str) -> Optional[Dict[str, Any]]:
        r = await self._get(f"/repos/{quote(owner)}/{quote(repo)}/pulls/{int(pr_number)}", access_token)
        if r.status_code != 200:
            return None
        p = r.json()
        return {
            "number": p["number"], "title": p["title"], "body": p.get("body") or "", "state": "merged" if p.get("merged") else p["state"],
            "author": (p.get("user") or {}).get("login"), "html_url": p["html_url"], "head_ref": p["head"]["ref"],
            "base_ref": p["base"]["ref"], "head_sha": p["head"]["sha"], "base_sha": p["base"]["sha"],
            "head_repo": ((p["head"].get("repo") or {}).get("full_name")),
        }

    async def get_pull_request_diff(self, owner: str, repo: str, pr_number: int, access_token: str) -> str | None:
        try:
            async with self._client(timeout=30.0) as client:
                r = await client.get(
                    f"/repos/{quote(owner)}/{quote(repo)}/pulls/{int(pr_number)}",
                    headers=self._headers(access_token, "application/vnd.github.v3.diff"),
                )
            if r.status_code == 200:
                return r.text
            logger.error(f"Failed to fetch PR diff: {r.status_code}")
            return None
        except httpx.HTTPError as e:
            logger.error(f"Failed to get PR diff: {e}")
            return None

    async def post_issue_comment(self, owner: str, repo: str, number: int, body: str, access_token: str) -> Dict[str, Any]:
        async with self._client() as client:
            r = await client.post(
                f"/repos/{quote(owner)}/{quote(repo)}/issues/{int(number)}/comments",
                headers=self._headers(access_token), json={"body": body[:65000]},
            )
        if r.status_code not in (200, 201):
            raise GitHubError(r.status_code, f"GitHub rejected the comment ({r.status_code})")
        data = r.json()
        return {"id": data.get("id"), "html_url": data.get("html_url")}
