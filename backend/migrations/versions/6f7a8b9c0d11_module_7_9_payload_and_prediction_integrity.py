"""Bind immutable payload hashes and non-null prediction timestamps.

Revision ID: 6f7a8b9c0d11
Revises: 5d6e7f8a9b10
"""

from alembic import op
import sqlalchemy as sa


revision = "6f7a8b9c0d11"
down_revision = "5d6e7f8a9b10"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "decisions",
        sa.Column("payload_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "approval_tasks",
        sa.Column("payload_hash", sa.String(length=64), nullable=True),
    )
    op.execute(
        sa.text(
            "UPDATE decisions SET authorization_status = 'revoked', "
            "revoked_at = COALESCE(revoked_at, now()) "
            "WHERE payload_hash IS NULL"
        )
    )
    op.execute(
        sa.text(
            "UPDATE ml_predictions SET created_at = now() "
            "WHERE created_at IS NULL"
        )
    )
    op.alter_column(
        "ml_predictions",
        "created_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
    )


def downgrade():
    op.alter_column(
        "ml_predictions",
        "created_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=True,
    )
    op.drop_column("approval_tasks", "payload_hash")
    op.drop_column("decisions", "payload_hash")
