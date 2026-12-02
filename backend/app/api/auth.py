"""GitHub OAuth login with CSRF-protected state, session cookies and revocable sessions."""
import hmac
import logging
import secrets
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings
from ..models import User
from ..services.github_client import GitHubClient, GitHubError
from ..services.github_tokens import delete_user_tokens, store_user_token
from ..utils.security import create_session_token
from .deps import SESSION_COOKIE, db_session, optional_user

logger = logging.getLogger(__name__)
router = APIRouter()

STATE_COOKIE = "aegis_oauth_state"
OAUTH_SCOPE = "repo read:org user:email"


def _frontend(path: str = "/") -> str:
    return settings.FRONTEND_ORIGIN.rstrip("/") + path


def _fail(reason: str) -> RedirectResponse:
    resp = RedirectResponse(_frontend("/?" + urlencode({"auth_error": reason})), status_code=302)
    resp.delete_cookie(STATE_COOKIE, path="/")
    return resp


@router.get("/login")
async def login():
    if not settings.GITHUB_CLIENT_ID:
        return _fail("github_oauth_not_configured")
    state = secrets.token_urlsafe(32)
    params = {"client_id": settings.GITHUB_CLIENT_ID, "scope": OAUTH_SCOPE, "redirect_uri": settings.oauth_redirect_uri, "state": state, "allow_signup": "true"}
    resp = RedirectResponse("https://github.com/login/oauth/authorize?" + urlencode(params), status_code=302)
    resp.set_cookie(STATE_COOKIE, state, max_age=600, httponly=True, secure=settings.cookie_secure, samesite="lax", path="/")
    return resp


@router.get("/callback")
async def callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None, session: AsyncSession = Depends(db_session)):
    if error:
        return _fail(error)
    expected = request.cookies.get(STATE_COOKIE)
    if not code or not state or not expected or not hmac.compare_digest(state, expected):
        return _fail("invalid_oauth_state")

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.post(
                "https://github.com/login/oauth/access_token",
                data={"client_id": settings.GITHUB_CLIENT_ID, "client_secret": settings.GITHUB_CLIENT_SECRET, "code": code, "redirect_uri": settings.oauth_redirect_uri},
                headers={"Accept": "application/json"},
            )
        token_data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        logger.error(f"OAuth token exchange failed: {e}")
        return _fail("token_exchange_failed")

    access_token = token_data.get("access_token")
    if not access_token:
        logger.warning(f"OAuth token exchange rejected: {token_data.get('error')}")
        return _fail("token_exchange_failed")

    gh = GitHubClient()
    try:
        profile = await gh.get_user(access_token)
    except (GitHubError, httpx.HTTPError):
        return _fail("github_profile_failed")
    email = profile.get("email") or await gh.get_primary_email(access_token)

    github_id = str(profile["id"])
    user = (await session.execute(select(User).where(User.github_id == github_id))).scalar_one_or_none()
    if user is None:
        user = User(github_id=github_id, login=profile.get("login") or github_id)
        session.add(user)
    user.login = profile.get("login") or user.login
    user.name = profile.get("name")
    user.email = email
    user.avatar_url = profile.get("avatar_url")
    await session.flush()
    await store_user_token(session, user.id, access_token, token_data.get("scope"), token_data.get("token_type"))
    await session.commit()

    token = create_session_token({"user_id": user.id, "sv": int(user.session_version or 0)})
    resp = RedirectResponse(_frontend("/dashboard"), status_code=302)
    resp.set_cookie(SESSION_COOKIE, token, max_age=settings.SESSION_TTL_SECONDS, httponly=True, secure=settings.cookie_secure, samesite="lax", path="/")
    resp.delete_cookie(STATE_COOKIE, path="/")
    return resp


@router.get("/me")
async def get_me(user: User | None = Depends(optional_user)):
    if user is None:
        return {"authenticated": False}
    return {
        "authenticated": True,
        "user": {"id": user.id, "login": user.login, "name": user.name, "email": user.email, "avatar_url": user.avatar_url},
    }


@router.post("/logout")
async def logout(response: Response, user: User | None = Depends(optional_user), session: AsyncSession = Depends(db_session)):
    """Revoke every session of the current user and forget their GitHub token."""
    if user is not None:
        user = await session.merge(user)
        user.session_version = int(user.session_version or 0) + 1
        await delete_user_tokens(session, user.id)
        await session.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"status": "logged_out"}
