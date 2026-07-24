"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-07-24

Creates the full settlement-ledger schema. Rather than duplicating every column
by hand (which risks drift from the ORM), we build the schema directly from the
declarative metadata, which is the single source of truth for the models.
"""
from __future__ import annotations

from alembic import op

from app.database import Base
import app.models  # noqa: F401  (register tables on Base.metadata)

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
