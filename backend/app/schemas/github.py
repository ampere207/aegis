from pydantic import BaseModel, Field


class GitHubTokenIn(BaseModel):
    access_token: str = Field(min_length=10, max_length=500)
    scope: str | None = None
    token_type: str | None = None
