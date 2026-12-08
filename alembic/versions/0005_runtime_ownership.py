"""Limit module writes to policy fields and scope history jobs to their roles."""

from pathlib import Path

from alembic import op
from app.db.sql import execute_sql_script

revision = "0005_runtime_ownership"
down_revision = "0004_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    execute_sql_script(
        op.get_bind(),
        Path(__file__).resolve().parents[2] / "schema" / "runtime_ownership.sql",
    )


def downgrade() -> None:
    raise NotImplementedError("Restore the prior database grants and job functions from backup.")
