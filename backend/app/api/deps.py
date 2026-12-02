"""Request dependencies: database session, authenticated user and repository ownership."""
from typing import AsyncIterator, Optional

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.db import async_session
from ..models import Repository, User
from ..utils.security import decode_session_token

SESSION_COOKIE = "aegis_session"


async def db_session() -> AsyncIterator[AsyncSession]:
    async with async_session() as session:
        yield session


async def user_from_token(session: AsyncSession, token: Optional[str]) -> Optional[User]:
    if not token:
        return None
    data = decode_session_token(token)
    if not data or "user_id" not in data:
        return None
    user = await session.get(User, data["user_id"])
    # Tokens issued before the user's last logout are revoked.
    if user is None or int(data.get("sv", 0)) != int(user.session_version or 0):
        return None
    return user


async def optional_user(request: Request, session: AsyncSession = Depends(db_session)) -> Optional[User]:
    return await user_from_token(session, request.cookies.get(SESSION_COOKIE))


async def current_user(request: Request, session: AsyncSession = Depends(db_session)) -> User:
    user = await user_from_token(session, request.cookies.get(SESSION_COOKIE))
    if user is None:
        raise HTTPException(status_code=401, detail="Unauthorized")
    return user


async def owned_repo(repo_id: int, user: User = Depends(current_user), session: AsyncSession = Depends(db_session)) -> Repository:
    """The repository, only if it belongs to the current user (404 otherwise, to avoid ID probing)."""
    repo = await session.get(Repository, repo_id)
    if repo is None or repo.user_id != user.id:
        raise HTTPException(status_code=404, detail="Repository not found")
    return repo


# Backwards-compatible helper used by older modules.
async def get_current_user(request: Request) -> Optional[User]:
    async with async_session() as session:
        return await user_from_token(session, request.cookies.get(SESSION_COOKIE))
