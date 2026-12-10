"""Add tenant-scoped verified feedback and model review records.

Revision ID: f11a10d4f221
Revises: e10a10d4f221
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "f11a10d4f221"
down_revision = "e10a10d4f221"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "verified_feedback",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("label", sa.String(30), nullable=False),
        sa.Column("provenance", sa.String(50), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("verified_by", postgresql.UUID(as_uuid=True)),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("tenant_id", "request_id", name="uq_feedback_tenant_request"),
        sa.ForeignKeyConstraint(["tenant_id", "request_id"], ["business_requests.tenant_id", "business_requests.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id", "verified_by"], ["users.tenant_id", "users.id"]),
        sa.CheckConstraint("label IN ('low','elevated')", name="ck_feedback_label"),
        sa.CheckConstraint("provenance = 'human_verified'", name="ck_feedback_provenance"),
        sa.CheckConstraint("NOT verified OR (verified_by IS NOT NULL AND verified_at IS NOT NULL)", name="ck_feedback_verified_provenance"),
    )
    op.create_index("ix_feedback_tenant_verified_created", "verified_feedback", ["tenant_id", "verified", "verified_at"])

    op.create_table(
        "model_datasets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.String(60), nullable=False),
        sa.Column("snapshot_hash", sa.String(64), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("train_count", sa.Integer(), nullable=False),
        sa.Column("validation_count", sa.Integer(), nullable=False),
        sa.Column("test_count", sa.Integer(), nullable=False),
        sa.Column("snapshot_json", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("tenant_id", "id", name="uq_model_datasets_tenant_id"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id", "created_by"], ["users.tenant_id", "users.id"]),
        sa.CheckConstraint("row_count >= 12 AND train_count >= 6 AND validation_count >= 2 AND test_count >= 2", name="ck_model_datasets_counts"),
        sa.CheckConstraint("length(snapshot_hash) = 64", name="ck_model_datasets_hash"),
    )
    op.create_index("ix_model_datasets_tenant_created", "model_datasets", ["tenant_id", "created_at"])

    op.create_table(
        "model_promotion_approvals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("model_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True)),
        sa.Column("requested_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("resolved_by", postgresql.UUID(as_uuid=True)),
        sa.Column("status", sa.String(30), nullable=False, server_default="pending"),
        sa.Column("evaluation_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("tenant_id", "model_id", name="uq_model_promotion_tenant_model"),
        sa.ForeignKeyConstraint(["tenant_id", "model_id"], ["ml_models.tenant_id", "ml_models.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id", "requested_by"], ["users.tenant_id", "users.id"], name="fk_model_promotion_requested_user"),
        sa.ForeignKeyConstraint(["tenant_id", "resolved_by"], ["users.tenant_id", "users.id"], name="fk_model_promotion_resolved_user"),
        sa.CheckConstraint("status IN ('pending','approved','rejected')", name="ck_model_promotion_status"),
    )

    op.create_table(
        "model_training_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("model_id", postgresql.UUID(as_uuid=True)),
        sa.Column("requested_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(30), nullable=False, server_default="pending"),
        sa.Column("feature_schema_version", sa.String(40), nullable=False, server_default="purchase-risk-features-v1"),
        sa.Column("configuration_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("error_category", sa.String(80)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("tenant_id", "id", name="uq_model_training_jobs_tenant_id"),
        sa.ForeignKeyConstraint(["tenant_id", "dataset_id"], ["model_datasets.tenant_id", "model_datasets.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "requested_by"], ["users.tenant_id", "users.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "model_id"], ["ml_models.tenant_id", "ml_models.id"]),
        sa.CheckConstraint("status IN ('pending','running','completed','failed')", name="ck_model_training_jobs_status"),
    )

    op.create_table(
        "model_drift_reports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("model_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("observed_count", sa.Integer(), nullable=False),
        sa.Column("baseline_distribution", postgresql.JSONB(), nullable=False),
        sa.Column("observed_distribution", postgresql.JSONB(), nullable=False),
        sa.Column("psi", sa.Float(), nullable=False),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("recommendation", sa.String(40), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["tenant_id", "model_id"], ["ml_models.tenant_id", "ml_models.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id", "created_by"], ["users.tenant_id", "users.id"]),
        sa.CheckConstraint("observed_count > 0 AND psi >= 0 AND threshold > 0", name="ck_model_drift_report_values"),
        sa.CheckConstraint("recommendation IN ('no_action','investigate')", name="ck_model_drift_recommendation"),
    )
    op.create_index("ix_model_drift_tenant_model_created", "model_drift_reports", ["tenant_id", "model_id", "created_at"])
    op.execute(sa.text("""
        CREATE FUNCTION reject_model_dataset_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF pg_trigger_depth() <= 1 THEN
                RAISE EXCEPTION 'model dataset snapshots are immutable';
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END;
        $$
    """))
    op.execute(sa.text("""
        CREATE TRIGGER trg_model_datasets_immutable
        BEFORE UPDATE OR DELETE ON model_datasets
        FOR EACH ROW EXECUTE FUNCTION reject_model_dataset_mutation()
    """))


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_model_datasets_immutable ON model_datasets")
    op.execute("DROP FUNCTION IF EXISTS reject_model_dataset_mutation()")
    op.drop_index("ix_model_drift_tenant_model_created", table_name="model_drift_reports")
    op.drop_table("model_drift_reports")
    op.drop_table("model_training_jobs")
    op.drop_table("model_promotion_approvals")
    op.drop_index("ix_model_datasets_tenant_created", table_name="model_datasets")
    op.drop_table("model_datasets")
    op.drop_index("ix_feedback_tenant_verified_created", table_name="verified_feedback")
    op.drop_table("verified_feedback")
