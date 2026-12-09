"""Use category-scoped natural identities and link retry attempts.

Revision ID: c9d14e6a8b30
Revises: b8d42e1c4f90
"""

from alembic import op
import sqlalchemy as sa


revision = "c9d14e6a8b30"
down_revision = "b8d42e1c4f90"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "business_requests",
        sa.Column("import_identity_key", sa.String(length=64), nullable=True),
    )
    op.create_index(
        "uq_business_requests_tenant_type_import_identity",
        "business_requests",
        ["tenant_id", "request_type", "import_identity_key"],
        unique=True,
    )

    op.add_column(
        "import_jobs",
        sa.Column("retry_of_id", sa.UUID(), nullable=True),
    )
    op.create_unique_constraint(
        "uq_import_jobs_tenant_retry_of",
        "import_jobs",
        ["tenant_id", "retry_of_id"],
    )
    op.create_foreign_key(
        "fk_import_jobs_tenant_retry_of_import_jobs",
        "import_jobs",
        "import_jobs",
        ["tenant_id", "retry_of_id"],
        ["tenant_id", "id"],
        ondelete="CASCADE",
    )


def downgrade():
    op.drop_constraint(
        "fk_import_jobs_tenant_retry_of_import_jobs",
        "import_jobs",
        type_="foreignkey",
    )
    op.drop_constraint(
        "uq_import_jobs_tenant_retry_of",
        "import_jobs",
        type_="unique",
    )
    op.drop_column("import_jobs", "retry_of_id")

    op.drop_index(
        "uq_business_requests_tenant_type_import_identity",
        table_name="business_requests",
    )
    op.drop_column("business_requests", "import_identity_key")
