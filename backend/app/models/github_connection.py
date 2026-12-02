from sqlalchemy import Column, Integer, String, DateTime, func
from .base import Base


class GitHubConnection(Base):
    __tablename__ = "github_connections"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    # Encrypted at rest (see utils.security.encrypt_secret). Never read this column directly:
    # use services.github_tokens.get_user_token().
    access_token = Column(String, nullable=False)
    scope = Column(String, nullable=True)
    token_type = Column(String, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
