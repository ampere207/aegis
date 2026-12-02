from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel


class AnalysisStatusEnum(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class AnalysisOut(BaseModel):
    id: int
    repository_id: int
    status: AnalysisStatusEnum
    analysis_type: Optional[str] = None
    pr_number: Optional[int] = None
    stage: Optional[str] = None
    progress: Optional[int] = None
    error_message: Optional[str] = None
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class FindingOut(BaseModel):
    id: int
    title: str
    description: str
    severity: str
    type: Optional[str] = None
    source: Optional[str] = None
    file_path: Optional[str] = None
    line_start: Optional[int] = None
    recommendation: Optional[str] = None
    extra_data: Optional[Any] = None

    class Config:
        from_attributes = True
