from datetime import datetime
from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship
from .base import Base


class Finding(Base):
    __tablename__ = "findings"

    id = Column(Integer, primary_key=True, index=True)
    analysis_id = Column(Integer, ForeignKey("analyses.id"), index=True)
    title = Column(String, nullable=False)
    description = Column(String, nullable=False)
    severity = Column(String, default="info")  # info, low, medium, high, critical
    type = Column(String)  # attack_path, injection, secret, architectural, ...
    source = Column(String, nullable=True)  # rules | llm
    file_path = Column(String, nullable=True)
    line_start = Column(Integer, nullable=True)
    recommendation = Column(Text, nullable=True)
    fingerprint = Column(String, nullable=True, index=True)
    extra_data = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.utcnow)

    analysis = relationship("Analysis", back_populates="findings")
