"""Register the permission for reading cars."""

from alembic import op

revision = "0006_cars_view_permission"
down_revision = "0005_runtime_ownership"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("INSERT INTO permissions (code) VALUES ('cars.view') ON CONFLICT DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM access_rights WHERE permission_code = 'cars.view'")
    op.execute("DELETE FROM permissions WHERE code = 'cars.view'")
