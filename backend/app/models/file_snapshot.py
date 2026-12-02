from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from .base import Base


class FileSnapshot(Base):
    """Cached extraction result per file, keyed by content hash. Enables incremental analysis."""

    __tablename__ = "file_snapshots"
    __table_args__ = (UniqueConstraint("repository_id", "path", name="uq_file_snapshots_repo_path"),)

    id = Column(Integer, primary_key=True)
    repository_id = Column(Integer, ForeignKey("repositories.id"), nullable=False, index=True)
    path = Column(String, nullable=False)
    sha256 = Column(String, nullable=False)
    language = Column(String, nullable=True)
    extractor_version = Column(String, nullable=False)
    result = Column(JSON, nullable=False)  # {"entities": [...], "calls": [...]}
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())
