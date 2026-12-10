"""Add tenant-scoped workflow idempotency and event history.

Revision ID: 2d7a4e91c6b3
Revises: 1c6a9f3d8e52
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "2d7a4e91c6b3"
down_revision = "1c6a9f3d8e52"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "workflow_runs",
        sa.Column("execution_token", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "agent_tasks",
        sa.Column("execution_token", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "ml_predictions",
        sa.Column("workflow_run_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_ml_predictions_tenant_id_workflow_runs",
        "ml_predictions",
        "workflow_runs",
        ["tenant_id", "workflow_run_id"],
        ["tenant_id", "id"],
    )
    op.create_unique_constraint(
        "uq_ml_predictions_tenant_workflow_run",
        "ml_predictions",
        ["tenant_id", "workflow_run_id"],
    )
    op.add_column(
        "llm_analyses",
        sa.Column("workflow_run_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_llm_analyses_tenant_id_workflow_runs",
        "llm_analyses",
        "workflow_runs",
        ["tenant_id", "workflow_run_id"],
        ["tenant_id", "id"],
    )
    op.create_unique_constraint(
        "uq_llm_analyses_tenant_workflow_run",
        "llm_analyses",
        ["tenant_id", "workflow_run_id"],
    )

    op.add_column(
        "workflow_runs",
        sa.Column("created_by", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_workflow_runs_tenant_id_users",
        "workflow_runs",
        "users",
        ["tenant_id", "created_by"],
        ["tenant_id", "id"],
    )
    op.add_column(
        "workflow_runs",
        sa.Column("idempotency_key", sa.String(length=200), nullable=True),
    )
    op.execute(
        sa.text(
            "UPDATE workflow_runs "
            "SET idempotency_key = 'legacy:' || CAST(id AS VARCHAR) "
            "WHERE idempotency_key IS NULL"
        )
    )
    op.alter_column(
        "workflow_runs",
        "idempotency_key",
        existing_type=sa.String(length=200),
        nullable=False,
    )
    op.create_unique_constraint(
        "uq_workflow_runs_tenant_idempotency",
        "workflow_runs",
        ["tenant_id", "idempotency_key"],
    )

    op.create_table(
        "workflow_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_run_id", sa.Uuid(), nullable=False),
        sa.Column("event_sequence", sa.Integer(), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("event_type", sa.String(length=80), nullable=False),
        sa.Column("from_state", sa.String(length=30), nullable=True),
        sa.Column("to_state", sa.String(length=30), nullable=True),
        sa.Column("step_key", sa.String(length=80), nullable=True),
        sa.Column("correlation_id", sa.Uuid(), nullable=False),
        sa.Column(
            "event_data",
            sa.JSON().with_variant(
                postgresql.JSONB(astext_type=sa.Text()),
                "postgresql",
            ),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "actor_user_id"],
            ["users.tenant_id", "users.id"],
            name="fk_workflow_events_tenant_id_users",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "workflow_run_id"],
            ["workflow_runs.tenant_id", "workflow_runs.id"],
            name="fk_workflow_events_tenant_id_workflow_runs",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_workflow_events"),
        sa.UniqueConstraint(
            "tenant_id",
            "workflow_run_id",
            "event_sequence",
            name="uq_workflow_events_run_sequence",
        ),
    )
    op.create_index(
        "ix_workflow_events_tenant_run_created",
        "workflow_events",
        ["tenant_id", "workflow_run_id", "created_at"],
    )


def downgrade():
    op.drop_index(
        "ix_workflow_events_tenant_run_created",
        table_name="workflow_events",
    )
    op.drop_table("workflow_events")
    op.drop_constraint(
        "uq_llm_analyses_tenant_workflow_run",
        "llm_analyses",
        type_="unique",
    )
    op.drop_constraint(
        "fk_llm_analyses_tenant_id_workflow_runs",
        "llm_analyses",
        type_="foreignkey",
    )
    op.drop_column("llm_analyses", "workflow_run_id")
    op.drop_constraint(
        "uq_ml_predictions_tenant_workflow_run",
        "ml_predictions",
        type_="unique",
    )
    op.drop_constraint(
        "fk_ml_predictions_tenant_id_workflow_runs",
        "ml_predictions",
        type_="foreignkey",
    )
    op.drop_column("ml_predictions", "workflow_run_id")
    op.drop_constraint(
        "uq_workflow_runs_tenant_idempotency",
        "workflow_runs",
        type_="unique",
    )
    op.drop_column("workflow_runs", "idempotency_key")
    op.drop_constraint(
        "fk_workflow_runs_tenant_id_users",
        "workflow_runs",
        type_="foreignkey",
    )
    op.drop_column("workflow_runs", "created_by")
    op.drop_column("agent_tasks", "execution_token")
    op.drop_column("workflow_runs", "execution_token")
