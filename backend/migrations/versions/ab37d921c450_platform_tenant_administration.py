"""Add platform administration, provisioning, invitations and audit records.

Revision ID: ab37d921c450
Revises: f11a10d4f221
"""

import re

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "ab37d921c450"
down_revision = "f11a10d4f221"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("tenants", sa.Column("slug", sa.String(80), nullable=True))
    op.add_column("tenants", sa.Column("timezone", sa.String(80), nullable=True))
    op.add_column("tenants", sa.Column("locale", sa.String(20), nullable=True))
    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT id, name FROM tenants ORDER BY id")).mappings()
    seen = set()
    for row in rows:
        base = re.sub(r"[^a-z0-9]+", "-", row["name"].lower()).strip("-")[:60] or "tenant"
        slug = base if base not in seen else f"{base}-{str(row['id']).replace('-', '')[:12]}"
        seen.add(slug)
        bind.execute(
            sa.text("UPDATE tenants SET slug=:slug, timezone='UTC', locale='en' WHERE id=:id"),
            {"slug": slug, "id": row["id"]},
        )
    op.alter_column(
        "tenants", "slug", nullable=False,
        server_default=sa.text("'tenant-' || substr(md5(random()::text || clock_timestamp()::text), 1, 12)"),
    )
    op.alter_column("tenants", "timezone", nullable=False, server_default="UTC")
    op.alter_column("tenants", "locale", nullable=False, server_default="en")
    op.create_unique_constraint("uq_tenants_slug", "tenants", ["slug"])

    op.create_table(
        "platform_admins",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("status", sa.String(30), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("email", name="uq_platform_admins_email"),
        sa.CheckConstraint("status IN ('active','suspended')", name="ck_platform_admin_status"),
    )
    op.create_table(
        "tenant_invitations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("role_name", sa.String(80), nullable=False, server_default="admin"),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("invited_by_platform_admin_id", postgresql.UUID(as_uuid=True)),
        sa.Column("invited_by_user_id", postgresql.UUID(as_uuid=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("token_hash", name="uq_tenant_invitations_token_hash"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["invited_by_platform_admin_id"], ["platform_admins.id"]),
        sa.CheckConstraint(
            "(invited_by_platform_admin_id IS NOT NULL) != (invited_by_user_id IS NOT NULL)",
            name="ck_tenant_invitation_single_inviter",
        ),
    )
    op.create_index("ix_tenant_invitations_tenant_email", "tenant_invitations", ["tenant_id", "email"])
    op.create_table(
        "platform_audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("actor_admin_id", postgresql.UUID(as_uuid=True)),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True)),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True)),
        sa.Column("metadata_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["actor_admin_id"], ["platform_admins.id"]),
    )
    op.create_index("ix_platform_audit_created", "platform_audit_events", ["created_at", "id"])


def downgrade():
    op.drop_index("ix_platform_audit_created", table_name="platform_audit_events")
    op.drop_table("platform_audit_events")
    op.drop_index("ix_tenant_invitations_tenant_email", table_name="tenant_invitations")
    op.drop_table("tenant_invitations")
    op.drop_table("platform_admins")
    op.drop_constraint("uq_tenants_slug", "tenants", type_="unique")
    op.drop_column("tenants", "locale")
    op.drop_column("tenants", "timezone")
    op.drop_column("tenants", "slug")
