import enum
from sqlalchemy import JSON, Column, DateTime, Enum, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import relationship
from .base import Base


class AnalysisStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class AnalysisType:
    FULL = "FULL"
    INCREMENTAL = "INCREMENTAL"
    PR = "PR"


class Analysis(Base):
    """One analysis job. Rows with status PENDING form the durable job queue (see app.worker)."""

    __tablename__ = "analyses"

    id = Column(Integer, primary_key=True, index=True)
    repository_id = Column(Integer, ForeignKey("repositories.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    pull_request_id = Column(Integer, ForeignKey("pull_requests.id"), nullable=True)
    parent_id = Column(Integer, ForeignKey("analyses.id"), nullable=True)  # previous baseline analysis

    status = Column(Enum(AnalysisStatus), nullable=False, default=AnalysisStatus.PENDING)
    analysis_type = Column(String, default=AnalysisType.FULL)  # FULL, INCREMENTAL, PR
    pr_number = Column(Integer, nullable=True)

    stage = Column(String, nullable=True)
    progress = Column(Integer, nullable=True)
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    error_message = Column(Text, nullable=True)
    head_sha = Column(String, nullable=True)
    summary = Column(JSON, nullable=True)

    created_at = Column(DateTime, server_default=func.now())
    started_at = Column(DateTime, nullable=True)
    heartbeat_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    repository = relationship("Repository", back_populates="analyses")
    findings = relationship("Finding", back_populates="analysis", cascade="all, delete-orphan")
    pull_request = relationship("PullRequest", back_populates="analyses")
    parent = relationship("Analysis", remote_side=[id], backref="children")
