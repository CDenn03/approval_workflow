"""Create app/maintenance roles and restrict prune execute.

Revision ID: 0003_maintenance_roles
Revises: 0002_history_partitioning
Create Date: 2026-12-07
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

from app.db.sql import execute_sql_script

revision = "0003_maintenance_roles"
down_revision = "0002_history_partitioning"
branch_labels = None
depends_on = None

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "schema"


def upgrade() -> None:
    execute_sql_script(op.get_bind(), SCHEMA_DIR / "maintenance_roles.sql")


def downgrade() -> None:
    raise NotImplementedError("Role downgrade is not supported.")
