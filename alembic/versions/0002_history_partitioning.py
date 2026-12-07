"""Convert approval_history to monthly partitions.

Revision ID: 0002_history_partitioning
Revises: 0001_baseline
Create Date: 2026-12-07
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

from app.db.sql import execute_sql_script

revision = "0002_history_partitioning"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "schema"


def upgrade() -> None:
    execute_sql_script(
        op.get_bind(), SCHEMA_DIR / "optional-history-partitioning.sql"
    )


def downgrade() -> None:
    raise NotImplementedError(
        "History partitioning downgrade is not supported; restore from backup."
    )
