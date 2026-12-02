"""Store a GitHub token supplied by the client (e.g. a fine-grained PAT) for the current user.

The token must belong to the same GitHub account as the signed-in user, and it is encrypted at rest.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import User
from ..schemas.github import GitHubTokenIn
from ..services.github_client import GitHubClient, GitHubError
from ..services.github_tokens import store_user_token
from .deps import current_user, db_session

router = APIRouter()


@router.post("/store-token")
async def store_token(payload: GitHubTokenIn, user: User = Depends(current_user), session: AsyncSession = Depends(db_session)):
    try:
        profile = await GitHubClient().get_user(payload.access_token)
    except GitHubError:
        raise HTTPException(status_code=400, detail="Token was rejected by GitHub")
    if str(profile.get("id")) != str(user.github_id):
        raise HTTPException(status_code=403, detail="Token belongs to a different GitHub account")
    await store_user_token(session, user.id, payload.access_token, payload.scope, payload.token_type)
    await session.commit()
    return {"status": "ok"}
