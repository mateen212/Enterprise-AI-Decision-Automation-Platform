"""Add model artifact, evaluation, and deployment metadata.

Revision ID: 8b7e3d1f6c42
Revises: 4f2c9a7d1b60
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "8b7e3d1f6c42"
down_revision = "4f2c9a7d1b60"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "ml_models",
        sa.Column("artifact_key", sa.String(length=500), nullable=True),
    )
    op.add_column(
        "ml_models",
        sa.Column("training_data_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "ml_models",
        sa.Column(
            "metrics_json",
            sa.JSON().with_variant(
                postgresql.JSONB(astext_type=sa.Text()),
                "postgresql",
            ),
            nullable=True,
        ),
    )
    op.add_column(
        "ml_models",
        sa.Column("trained_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "ml_models",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "ml_predictions",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "ml_model_deployments",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("task_type", sa.String(length=80), nullable=False),
        sa.Column("model_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_ml_model_deployments_tenant_id_tenants",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "model_id"],
            ["ml_models.tenant_id", "ml_models.id"],
            name="fk_ml_model_deployments_tenant_model",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "tenant_id",
            "task_type",
            name="pk_ml_model_deployments",
        ),
    )


def downgrade():
    op.drop_table("ml_model_deployments")
    op.drop_column("ml_predictions", "created_at")
    op.drop_column("ml_models", "created_at")
    op.drop_column("ml_models", "trained_at")
    op.drop_column("ml_models", "metrics_json")
    op.drop_column("ml_models", "training_data_hash")
    op.drop_column("ml_models", "artifact_key")
