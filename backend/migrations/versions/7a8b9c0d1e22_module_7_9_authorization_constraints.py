"""Add authorization lifecycle and payload database constraints.

Revision ID: 7a8b9c0d1e22
Revises: 6f7a8b9c0d11
"""

from alembic import op


revision = "7a8b9c0d1e22"
down_revision = "6f7a8b9c0d11"
branch_labels = None
depends_on = None


def upgrade():
    op.create_check_constraint(
        "ck_policies_effective_expiry",
        "policies",
        "expires_at IS NULL OR expires_at > effective_at",
    )
    op.create_check_constraint(
        "ck_decisions_authorization_status",
        "decisions",
        "authorization_status IN ('authoritative','superseded','revoked')",
    )
    op.create_check_constraint(
        "ck_decisions_payload_hash",
        "decisions",
        "payload_hash IS NULL OR length(payload_hash) = 64",
    )
    op.create_check_constraint(
        "ck_approval_tasks_status",
        "approval_tasks",
        "status IN ('pending','assigned','escalated','approved','rejected','expired','cancelled')",
    )
    op.create_check_constraint(
        "ck_approval_tasks_payload_hash",
        "approval_tasks",
        "payload_hash IS NULL OR length(payload_hash) = 64",
    )
    op.create_check_constraint(
        "ck_automation_actions_status",
        "automation_actions",
        "status IN ('pending','completed','failed','uncertain','cancelled')",
    )
    op.create_check_constraint(
        "ck_automation_actions_payload_hash",
        "automation_actions",
        "payload_hash IS NULL OR length(payload_hash) = 64",
    )
    op.create_check_constraint(
        "ck_ml_predictions_confidence",
        "ml_predictions",
        "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
    )


def downgrade():
    op.drop_constraint(
        "ck_ml_predictions_confidence",
        "ml_predictions",
        type_="check",
    )
    op.drop_constraint(
        "ck_automation_actions_payload_hash",
        "automation_actions",
        type_="check",
    )
    op.drop_constraint(
        "ck_automation_actions_status",
        "automation_actions",
        type_="check",
    )
    op.drop_constraint(
        "ck_approval_tasks_payload_hash",
        "approval_tasks",
        type_="check",
    )
    op.drop_constraint(
        "ck_approval_tasks_status",
        "approval_tasks",
        type_="check",
    )
    op.drop_constraint(
        "ck_decisions_payload_hash",
        "decisions",
        type_="check",
    )
    op.drop_constraint(
        "ck_decisions_authorization_status",
        "decisions",
        type_="check",
    )
    op.drop_constraint(
        "ck_policies_effective_expiry",
        "policies",
        type_="check",
    )
