"""Strengthen policy, approval, decision and automation authorization history.

Revision ID: 5d6e7f8a9b10
Revises: 4a9d7f2b6c13
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "5d6e7f8a9b10"
down_revision = "4a9d7f2b6c13"
branch_labels = None
depends_on = None


JSON_VARIANT = sa.JSON().with_variant(
    postgresql.JSONB(astext_type=sa.Text()),
    "postgresql",
)


def upgrade():
    op.add_column(
        "policies",
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "policies",
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "policies",
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "policies",
        sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        sa.text(
            "UPDATE policies SET effective_at = COALESCE(effective_at, created_at)"
        )
    )
    op.execute(
        sa.text(
            "UPDATE policies SET activated_at = COALESCE(activated_at, created_at) "
            "WHERE active = true"
        )
    )
    op.alter_column(
        "policies",
        "effective_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
    )
    op.execute(
        sa.text(
            "WITH ranked AS ("
            "SELECT id, tenant_id, policy_type, version, "
            "row_number() OVER ("
            "PARTITION BY tenant_id, policy_type ORDER BY created_at DESC, id DESC"
            ") AS rn FROM policies WHERE active = true"
            "), deactivated AS ("
            "UPDATE policies p SET active = false,"
            "deactivated_at = COALESCE(p.deactivated_at, now()) "
            "FROM ranked r WHERE p.id = r.id AND r.rn > 1 "
            "RETURNING p.id, p.tenant_id, p.policy_type, p.version"
            ") INSERT INTO audit_logs "
            "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
            "SELECT gen_random_uuid(), d.tenant_id, NULL, 'policy', d.id, "
            "'policy_deactivated_duplicate_active_resolution', "
            "jsonb_build_object('policy_type', d.policy_type, 'version', d.version, "
            "'resolution', 'duplicate_active_policy_migration_resolution'), now() "
            "FROM deactivated d"
        )
    )
    op.create_index(
        "uq_policies_tenant_active_type",
        "policies",
        ["tenant_id", "policy_type"],
        unique=True,
        postgresql_where=sa.text("active = true"),
    )

    op.add_column(
        "decisions",
        sa.Column("policy_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "decisions",
        sa.Column("policy_version", sa.String(length=40), nullable=True),
    )
    op.add_column(
        "decisions",
        sa.Column("policy_snapshot", JSON_VARIANT, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.add_column(
        "decisions",
        sa.Column("evidence_snapshot", JSON_VARIANT, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.add_column(
        "decisions",
        sa.Column("authorization_status", sa.String(length=30), nullable=False, server_default="authoritative"),
    )
    op.add_column(
        "decisions",
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "decisions",
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        sa.text(
            "UPDATE decisions SET authorization_status = 'revoked', "
            "revoked_at = COALESCE(revoked_at, now()) "
            "WHERE policy_id IS NULL"
        )
    )
    op.create_foreign_key(
        "fk_decisions_tenant_policy",
        "decisions",
        "policies",
        ["tenant_id", "policy_id"],
        ["tenant_id", "id"],
    )
    op.alter_column("decisions", "policy_snapshot", server_default=None)
    op.alter_column("decisions", "evidence_snapshot", server_default=None)
    op.alter_column("decisions", "authorization_status", server_default=None)

    op.add_column(
        "approval_tasks",
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "approval_tasks",
        sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "approval_tasks",
        sa.Column("escalation_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.alter_column("approval_tasks", "escalation_count", server_default=None)

    op.add_column(
        "automation_actions",
        sa.Column("workflow_run_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "automation_actions",
        sa.Column("policy_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "automation_actions",
        sa.Column("policy_version", sa.String(length=40), nullable=True),
    )
    op.add_column(
        "automation_actions",
        sa.Column("approval_task_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "automation_actions",
        sa.Column("payload_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "automation_actions",
        sa.Column("authorization_snapshot", JSON_VARIANT, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.create_foreign_key(
        "fk_automation_actions_tenant_policy",
        "automation_actions",
        "policies",
        ["tenant_id", "policy_id"],
        ["tenant_id", "id"],
    )
    op.alter_column("automation_actions", "authorization_snapshot", server_default=None)
    op.create_index(
        "ix_automation_actions_tenant_request_action",
        "automation_actions",
        ["tenant_id", "request_id", "action_type"],
    )


def downgrade():
    op.drop_index(
        "ix_automation_actions_tenant_request_action",
        table_name="automation_actions",
    )
    op.drop_constraint(
        "fk_automation_actions_tenant_policy",
        "automation_actions",
        type_="foreignkey",
    )
    op.drop_column("automation_actions", "authorization_snapshot")
    op.drop_column("automation_actions", "payload_hash")
    op.drop_column("automation_actions", "approval_task_id")
    op.drop_column("automation_actions", "policy_version")
    op.drop_column("automation_actions", "policy_id")
    op.drop_column("automation_actions", "workflow_run_id")

    op.drop_column("approval_tasks", "escalation_count")
    op.drop_column("approval_tasks", "escalated_at")
    op.drop_column("approval_tasks", "assigned_at")

    op.drop_constraint(
        "fk_decisions_tenant_policy",
        "decisions",
        type_="foreignkey",
    )
    op.drop_column("decisions", "revoked_at")
    op.drop_column("decisions", "superseded_at")
    op.drop_column("decisions", "authorization_status")
    op.drop_column("decisions", "evidence_snapshot")
    op.drop_column("decisions", "policy_snapshot")
    op.drop_column("decisions", "policy_version")
    op.drop_column("decisions", "policy_id")

    op.drop_index("uq_policies_tenant_active_type", table_name="policies")
    op.drop_column("policies", "deactivated_at")
    op.drop_column("policies", "activated_at")
    op.drop_column("policies", "expires_at")
    op.drop_column("policies", "effective_at")
