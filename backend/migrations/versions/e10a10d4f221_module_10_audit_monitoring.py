"""Add linked audit fields and append-only database protection.

Revision ID: e10a10d4f221
Revises: d5b4e0a7c91f
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "e10a10d4f221"
down_revision = "d5b4e0a7c91f"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "audit_logs",
        sa.Column("event_type", sa.String(120), nullable=False, server_default="legacy"),
    )
    op.add_column("audit_logs", sa.Column("request_id", postgresql.UUID(as_uuid=True)))
    op.add_column("audit_logs", sa.Column("workflow_run_id", postgresql.UUID(as_uuid=True)))
    op.add_column("audit_logs", sa.Column("decision_id", postgresql.UUID(as_uuid=True)))
    op.add_column("audit_logs", sa.Column("approval_id", postgresql.UUID(as_uuid=True)))
    op.add_column(
        "audit_logs",
        sa.Column("automation_action_id", postgresql.UUID(as_uuid=True)),
    )
    op.add_column("audit_logs", sa.Column("outcome", sa.String(40)))
    op.add_column(
        "audit_logs",
        sa.Column("source", sa.String(80), nullable=False, server_default="legacy"),
    )
    op.add_column(
        "audit_logs",
        sa.Column("schema_version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.execute(sa.text("UPDATE audit_logs SET event_type = action WHERE event_type = 'legacy'"))
    op.create_index(
        "ix_audit_logs_tenant_event_created",
        "audit_logs",
        ["tenant_id", "event_type", "created_at"],
    )
    op.create_index(
        "ix_audit_logs_tenant_request_created",
        "audit_logs",
        ["tenant_id", "request_id", "created_at"],
    )
    op.execute(sa.text("""
        CREATE FUNCTION reject_audit_log_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF pg_trigger_depth() <= 1 THEN
                RAISE EXCEPTION 'audit log records are append-only';
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END;
        $$
    """))
    op.execute(sa.text("""
        CREATE TRIGGER trg_audit_logs_append_only
        BEFORE UPDATE OR DELETE ON audit_logs
        FOR EACH ROW EXECUTE FUNCTION reject_audit_log_mutation()
    """))


def downgrade():
    raise RuntimeError(
        "Audit history is append-only; restore a verified backup or use a forward migration."
    )
