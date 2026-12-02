from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import relationship
from .base import Base


class Repository(Base):
    __tablename__ = "repositories"
    __table_args__ = (UniqueConstraint("user_id", "full_name", name="uq_repositories_user_full_name"),)

    id = Column(Integer, primary_key=True, index=True)
    owner = Column(String, nullable=False)
    name = Column(String, nullable=False)
    full_name = Column(String, nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)  # the importer / owner in Aegis
    github_id = Column(BigInteger, nullable=True)
    description = Column(String, nullable=True)
    html_url = Column(String, nullable=False)
    visibility = Column(String, nullable=True)
    default_branch = Column(String, nullable=True)
    last_commit_sha = Column(String, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    pull_requests = relationship("PullRequest", back_populates="repository", cascade="all, delete-orphan")
    analyses = relationship("Analysis", back_populates="repository", cascade="all, delete-orphan")
