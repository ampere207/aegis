"""Storage and retrieval of users' GitHub access tokens (encrypted at rest)."""
import logging
from typing import Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import GitHubConnection
from ..utils.security import decrypt_secret, encrypt_secret, is_encrypted

logger = logging.getLogger(__name__)


async def store_user_token(session: AsyncSession, user_id: int, access_token: str, scope: Optional[str], token_type: Optional[str]) -> None:
    """Replace the user's stored token (one active connection per user)."""
    await session.execute(delete(GitHubConnection).where(GitHubConnection.user_id == user_id))
    session.add(GitHubConnection(user_id=user_id, access_token=encrypt_secret(access_token), scope=scope, token_type=token_type))


async def get_user_token(session: AsyncSession, user_id: int) -> Optional[str]:
    conn = (
        await session.execute(
            select(GitHubConnection).where(GitHubConnection.user_id == user_id).order_by(GitHubConnection.created_at.desc(), GitHubConnection.id.desc()).limit(1)
        )
    ).scalar_one_or_none()
    if conn is None:
        return None
    token = decrypt_secret(conn.access_token)
    if token and not is_encrypted(conn.access_token):
        # Opportunistically encrypt tokens stored by older versions.
        conn.access_token = encrypt_secret(token)
        await session.commit()
    return token


async def delete_user_tokens(session: AsyncSession, user_id: int) -> None:
    await session.execute(delete(GitHubConnection).where(GitHubConnection.user_id == user_id))
