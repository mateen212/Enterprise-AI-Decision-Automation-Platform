"""Constrain tenant user invitations to an inviter in the same tenant.

Revision ID: d2471c9e83aa
Revises: c1e93ab7420f
"""

from alembic import op


revision = "d2471c9e83aa"
down_revision = "c1e93ab7420f"
branch_labels = None
depends_on = None


def upgrade():
    op.create_foreign_key(
        "fk_tenant_invitation_inviter_user",
        "tenant_invitations",
        "users",
        ["tenant_id", "invited_by_user_id"],
        ["tenant_id", "id"],
    )


def downgrade():
    op.drop_constraint(
        "fk_tenant_invitation_inviter_user", "tenant_invitations", type_="foreignkey"
    )
