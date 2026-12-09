"""add tenant-scoped import fingerprint uniqueness

Revision ID: b8d42e1c4f90
Revises: a31f7c4d9e62
Create Date: 2026-12-10
"""

from alembic import op
import sqlalchemy as sa


revision = "b8d42e1c4f90"
down_revision = "a31f7c4d9e62"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "business_requests",
        sa.Column("import_fingerprint", sa.String(length=64), nullable=True),
    )
    op.execute(
        """
        UPDATE business_requests
        SET import_fingerprint = payload->>'_import_fingerprint'
        WHERE payload ? '_import_fingerprint'
          AND payload->>'_import_fingerprint' ~ '^[0-9a-f]{64}$'
        """
    )
    op.create_index(
        "uq_business_requests_tenant_import_fingerprint",
        "business_requests",
        ["tenant_id", "import_fingerprint"],
        unique=True,
    )


def downgrade():
    op.drop_index(
        "uq_business_requests_tenant_import_fingerprint",
        table_name="business_requests",
    )
    op.drop_column("business_requests", "import_fingerprint")
