"""Add Module 8 decision and approval concurrency constraints.

Revision ID: 3e8b1c2d4f75
Revises: 2d7a4e91c6b3
"""

from alembic import op


revision = "3e8b1c2d4f75"
down_revision = "2d7a4e91c6b3"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint(
        "uq_decisions_tenant_workflow_run",
        "decisions",
        ["tenant_id", "workflow_run_id"],
    )
    op.create_unique_constraint(
        "uq_approval_tasks_tenant_decision",
        "approval_tasks",
        ["tenant_id", "decision_id"],
    )


def downgrade():
    op.drop_constraint(
        "uq_approval_tasks_tenant_decision",
        "approval_tasks",
        type_="unique",
    )
    op.drop_constraint(
        "uq_decisions_tenant_workflow_run",
        "decisions",
        type_="unique",
    )
