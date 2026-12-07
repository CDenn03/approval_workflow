"""Baseline: design schema, draft collaborators, cars seed.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-05-07
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

from app.db.sql import execute_sql_script

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "schema"


def upgrade() -> None:
    connection = op.get_bind()
    execute_sql_script(connection, SCHEMA_DIR / "postgres.sql")
    execute_sql_script(connection, SCHEMA_DIR / "draft_collaborators.sql")
    execute_sql_script(connection, SCHEMA_DIR / "seed_cars.sql")


def downgrade() -> None:
    raise NotImplementedError("Baseline downgrade is not supported; drop the database instead.")
