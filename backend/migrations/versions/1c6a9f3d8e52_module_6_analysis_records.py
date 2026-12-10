"""Persist tenant-scoped structured LLM analyses.

Revision ID: 1c6a9f3d8e52
Revises: 8b7e3d1f6c42
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "1c6a9f3d8e52"
down_revision = "8b7e3d1f6c42"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "llm_analyses",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("provider_name", sa.String(length=80), nullable=False),
        sa.Column("model_name", sa.String(length=150), nullable=False),
        sa.Column("prompt_version", sa.String(length=40), nullable=False),
        sa.Column(
            "result_json",
            sa.JSON().with_variant(
                postgresql.JSONB(astext_type=sa.Text()),
                "postgresql",
            ),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "request_id"],
            ["business_requests.tenant_id", "business_requests.id"],
            name="fk_llm_analyses_tenant_request",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_llm_analyses"),
        sa.UniqueConstraint(
            "tenant_id",
            "id",
            name="uq_llm_analyses_tenant_id",
        ),
    )
    op.create_index(
        "ix_llm_analyses_tenant_request_created",
        "llm_analyses",
        ["tenant_id", "request_id", "created_at"],
    )


def downgrade():
    op.drop_index(
        "ix_llm_analyses_tenant_request_created",
        table_name="llm_analyses",
    )
    op.drop_table("llm_analyses")
