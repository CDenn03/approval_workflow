"""Add local identity, authorization, and session storage."""

from pathlib import Path

from alembic import op

from app.db.sql import execute_sql_script

revision = "0004_identity"
down_revision = "0003_maintenance_roles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    execute_sql_script(
        op.get_bind(), Path(__file__).resolve().parents[2] / "schema" / "identity.sql"
    )


def downgrade() -> None:
    raise NotImplementedError("Identity downgrade requires restoring the pre-upgrade backup.")
