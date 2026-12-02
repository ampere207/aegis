"""Aegis schema (idempotent).

Revision ID: 0001_initial
Revises:
Create Date: 2025-11-01

The schema is defined by the SQLAlchemy models and kept current by app.core.schema, which the
application also runs at startup. This migration delegates to it so Alembic and the app can never
disagree, and so it is safe on databases that were created before Alembic was adopted.
"""
from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.core.schema import upgrade_schema

    upgrade_schema(op.get_bind())


def downgrade() -> None:
    raise NotImplementedError("Downgrades are not supported; restore from backup instead.")
