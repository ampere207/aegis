from typing import Optional

from pydantic import BaseModel, Field


class RepositoryIn(BaseModel):
    """Import request. Only `full_name` is trusted; everything else is re-fetched from GitHub."""
    full_name: str = Field(min_length=3, max_length=200)
    owner: Optional[str] = None
    name: Optional[str] = None
    html_url: Optional[str] = None
    clone_url: Optional[str] = None
    description: Optional[str] = None
    visibility: Optional[str] = None


class RepositoryOut(BaseModel):
    id: int
    owner: str
    name: str
    full_name: str
    html_url: str
    description: Optional[str] = None
    visibility: Optional[str] = None

    class Config:
        from_attributes = True


class PRCommentIn(BaseModel):
    analysis_id: Optional[int] = None
