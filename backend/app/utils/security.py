"""Session tokens and secret-at-rest encryption."""
import base64
import hashlib
import logging
import time

import jwt
from cryptography.fernet import Fernet, InvalidToken

from ..core.config import settings

logger = logging.getLogger(__name__)

_ALGORITHM = "HS256"
_ENC_PREFIX = "enc:v1:"


# ---------------------------------------------------------------------------
# Session JWTs
# ---------------------------------------------------------------------------

def create_session_token(payload: dict, exp: int | None = None) -> str:
    """Sign a session token. `payload` should contain `user_id` and `sv` (session version)."""
    now = int(time.time())
    to_encode = payload.copy()
    to_encode.update({"iat": now, "exp": now + (exp or settings.SESSION_TTL_SECONDS)})
    return jwt.encode(to_encode, settings.secret_key, algorithm=_ALGORITHM)


def decode_session_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, settings.secret_key, algorithms=[_ALGORITHM])
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Token encryption (GitHub access tokens at rest)
# ---------------------------------------------------------------------------

def _fernet() -> Fernet:
    if settings.TOKEN_ENCRYPTION_KEY:
        key = settings.TOKEN_ENCRYPTION_KEY.encode()
    else:
        digest = hashlib.sha256(b"aegis-token-encryption:" + settings.secret_key.encode()).digest()
        key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


def encrypt_secret(value: str) -> str:
    return _ENC_PREFIX + _fernet().encrypt(value.encode()).decode()


def decrypt_secret(value: str | None) -> str | None:
    """Decrypt a stored secret. Values written before encryption existed are returned as-is."""
    if not value:
        return None
    if not value.startswith(_ENC_PREFIX):
        return value
    try:
        return _fernet().decrypt(value[len(_ENC_PREFIX):].encode()).decode()
    except InvalidToken:
        logger.error("Could not decrypt stored secret (was SECRET_KEY or TOKEN_ENCRYPTION_KEY rotated?)")
        return None


def is_encrypted(value: str | None) -> bool:
    return bool(value) and value.startswith(_ENC_PREFIX)
