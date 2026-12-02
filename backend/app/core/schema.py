"""Schema management shared by app startup and Alembic.

`create_all` creates missing tables but never alters existing ones, so databases created by
earlier versions of Aegis are brought up to date with idempotent DDL below. Every statement is
safe to run repeatedly.
"""
import logging

from sqlalchemy import text
from sqlalchemy.engine import Connection

from ..models import Base

logger = logging.getLogger(__name__)

_UPGRADE_STATEMENTS = [
    # users
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS avatar_url VARCHAR",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS session_version INTEGER NOT NULL DEFAULT 0",
    # repositories: unique per importer instead of globally
    "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS github_id BIGINT",
    "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS default_branch VARCHAR",
    "ALTER TABLE repositories ADD COLUMN IF NOT EXISTS last_commit_sha VARCHAR",
    "ALTER TABLE repositories DROP CONSTRAINT IF EXISTS repositories_full_name_key",
    "DROP INDEX IF EXISTS ix_repositories_full_name_unique",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_repositories_user_full_name ON repositories (user_id, full_name)",
    "CREATE INDEX IF NOT EXISTS ix_repositories_full_name ON repositories (full_name)",
    # analyses: job queue + lifecycle columns
    "ALTER TABLE analyses ADD COLUMN IF NOT EXISTS pr_number INTEGER",
    "ALTER TABLE analyses ADD COLUMN IF NOT EXISTS stage VARCHAR",
    "ALTER TABLE analyses ADD COLUMN IF NOT EXISTS progress INTEGER",
    "ALTER TABLE analyses ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE analyses ADD COLUMN IF NOT EXISTS error_message TEXT",
    "ALTER TABLE analyses ADD COLUMN IF NOT EXISTS head_sha VARCHAR",
    "ALTER TABLE analyses ADD COLUMN IF NOT EXISTS summary JSON",
    "ALTER TABLE analyses ADD COLUMN IF NOT EXISTS started_at TIMESTAMP",
    "ALTER TABLE analyses ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMP",
    "ALTER TABLE analyses ADD COLUMN IF NOT EXISTS completed_at TIMESTAMP",
    "CREATE INDEX IF NOT EXISTS ix_analyses_repository_id ON analyses (repository_id)",
    "CREATE INDEX IF NOT EXISTS ix_analyses_status_created ON analyses (status, created_at)",
    # findings
    "ALTER TABLE findings ADD COLUMN IF NOT EXISTS source VARCHAR",
    "ALTER TABLE findings ADD COLUMN IF NOT EXISTS file_path VARCHAR",
    "ALTER TABLE findings ADD COLUMN IF NOT EXISTS line_start INTEGER",
    "ALTER TABLE findings ADD COLUMN IF NOT EXISTS recommendation TEXT",
    "ALTER TABLE findings ADD COLUMN IF NOT EXISTS fingerprint VARCHAR",
    "CREATE INDEX IF NOT EXISTS ix_findings_analysis_id ON findings (analysis_id)",
    # pull requests
    "ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS head_sha VARCHAR",
    "ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS author VARCHAR",
    "ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS html_url VARCHAR",
    # github connections
    "CREATE INDEX IF NOT EXISTS ix_github_connections_user_id ON github_connections (user_id)",
]


def upgrade_schema(connection: Connection) -> None:
    """Create missing tables and apply idempotent column/constraint upgrades (sync connection)."""
    if connection.dialect.name == "postgresql":
        # Serialize concurrent upgrades (API + several workers starting at once); released at commit.
        connection.execute(text("SELECT pg_advisory_xact_lock(724501)"))
    Base.metadata.create_all(bind=connection)
    if connection.dialect.name != "postgresql":
        return
    for stmt in _UPGRADE_STATEMENTS:
        connection.execute(text(stmt))
    logger.info("Database schema is up to date")
