"""Make initial platform bootstrap idempotent under concurrent requests.

Revision ID: c1e93ab7420f
Revises: ab37d921c450
"""

from alembic import op
import sqlalchemy as sa


revision = "c1e93ab7420f"
down_revision = "ab37d921c450"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("platform_admins", sa.Column("bootstrap_key", sa.String(20), nullable=True))
    op.create_unique_constraint(
        "uq_platform_admin_bootstrap_key", "platform_admins", ["bootstrap_key"]
    )


def downgrade():
    op.drop_constraint("uq_platform_admin_bootstrap_key", "platform_admins", type_="unique")
    op.drop_column("platform_admins", "bootstrap_key")
