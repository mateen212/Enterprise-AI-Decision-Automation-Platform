"""Add Module 9 mock automation request/action uniqueness.

Revision ID: 4a9d7f2b6c13
Revises: 3e8b1c2d4f75
"""

from alembic import op


revision = "4a9d7f2b6c13"
down_revision = "3e8b1c2d4f75"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint(
        "uq_automation_actions_tenant_request_action",
        "automation_actions",
        ["tenant_id", "request_id", "action_type"],
    )


def downgrade():
    op.drop_constraint(
        "uq_automation_actions_tenant_request_action",
        "automation_actions",
        type_="unique",
    )
