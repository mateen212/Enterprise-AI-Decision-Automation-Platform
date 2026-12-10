"""Track prediction timestamp provenance and invalidate unverifiable authority.

Adds a nullable prediction payload hash and default-unverified timestamp fields.
Existing predictions retain their original timestamp values but are labeled
unverified. Since the migration cannot prove which decisions relied on
migration-generated timestamps, it revokes all authoritative decisions, cancels
active approvals and retryable automation, marks completed automation as
historically invalidated without deleting its result, and returns finalized
requests to review. The source rehearsal had no Module 7–9 rows, so it observed
zero data-row changes. PostgreSQL JSONB, gen_random_uuid(), and the existing
tenant-scoped audit/request-event foreign keys are assumed. Downgrade is
intentionally blocked; recovery requires a verified backup or a forward
migration.

Revision ID: a73e91c5d042
Revises: 9c4b2a1f7e60
"""

from alembic import op
import sqlalchemy as sa


revision = "a73e91c5d042"
down_revision = "9c4b2a1f7e60"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "ml_predictions",
        sa.Column("payload_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "ml_predictions",
        sa.Column(
            "created_at_verified",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "ml_predictions",
        sa.Column(
            "created_at_provenance",
            sa.String(length=32),
            nullable=False,
            server_default="unknown",
        ),
    )
    op.create_check_constraint(
        "ck_ml_predictions_payload_hash",
        "ml_predictions",
        "payload_hash IS NULL OR payload_hash ~ '^[0-9a-f]{64}$'",
    )
    op.create_check_constraint(
        "ck_ml_predictions_timestamp_provenance",
        "ml_predictions",
        "created_at_provenance IN ('unknown','application_prediction')",
    )
    op.create_check_constraint(
        "ck_ml_predictions_timestamp_verified",
        "ml_predictions",
        "NOT created_at_verified OR "
        "(created_at IS NOT NULL AND created_at_provenance = 'application_prediction')",
    )

    op.execute(sa.text(
        "CREATE TEMP TABLE _untrusted_prediction_authority "
        "ON COMMIT DROP AS SELECT id, tenant_id, request_id "
        "FROM decisions WHERE authorization_status = 'authoritative'"
    ))

    op.execute(sa.text(
        "INSERT INTO audit_logs "
        "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
        "SELECT gen_random_uuid(), p.tenant_id, NULL, 'ml_prediction', p.id, "
        "'prediction_timestamp_marked_unverified', "
        "jsonb_build_object('migration', 'a73e91c5d042', "
        "'created_at_preserved', p.created_at, 'provenance', 'unknown'), now() "
        "FROM ml_predictions p"
    ))

    op.execute(sa.text(
        "INSERT INTO audit_logs "
        "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
        "SELECT gen_random_uuid(), d.tenant_id, NULL, 'decision', d.id, "
        "'decision_revoked_unverified_prediction_timestamp', "
        "jsonb_build_object('migration', 'a73e91c5d042', "
        "'reason', 'historical_prediction_timestamp_provenance_unavailable'), now() "
        "FROM decisions d JOIN _untrusted_prediction_authority u ON u.id = d.id"
    ))
    op.execute(sa.text(
        "UPDATE decisions SET authorization_status = 'revoked', "
        "revoked_at = COALESCE(revoked_at, now()) "
        "WHERE id IN (SELECT id FROM _untrusted_prediction_authority)"
    ))

    op.execute(sa.text(
        "INSERT INTO audit_logs "
        "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
        "SELECT gen_random_uuid(), a.tenant_id, NULL, 'approval_task', a.id, "
        "'approval_cancelled_unverified_prediction_timestamp', "
        "jsonb_build_object('migration', 'a73e91c5d042', 'previous_status', a.status), now() "
        "FROM approval_tasks a JOIN _untrusted_prediction_authority u "
        "ON u.id = a.decision_id "
        "WHERE a.status IN ('pending','assigned','escalated','approved')"
    ))
    op.execute(sa.text(
        "UPDATE approval_tasks SET status = 'cancelled', "
        "resolved_at = COALESCE(resolved_at, now()), "
        "comments = 'Cancelled: decision evidence timestamp provenance is unverified' "
        "WHERE status IN ('pending','assigned','escalated','approved') "
        "AND decision_id IN (SELECT id FROM _untrusted_prediction_authority)"
    ))

    op.execute(sa.text(
        "INSERT INTO audit_logs "
        "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
        "SELECT gen_random_uuid(), a.tenant_id, NULL, 'automation_action', a.id, "
        "'automation_authority_invalidated_unverified_prediction_timestamp', "
        "jsonb_build_object('migration', 'a73e91c5d042', 'previous_status', a.status, "
        "'completed_action_preserved', (a.status = 'completed')), now() "
        "FROM automation_actions a JOIN _untrusted_prediction_authority u "
        "ON u.id = a.decision_id WHERE a.status != 'cancelled'"
    ))
    op.execute(sa.text(
        "UPDATE automation_actions SET status = 'cancelled', "
        "result = COALESCE(result, '{}'::jsonb) || jsonb_build_object(" 
        "'authorization_invalidated', true, "
        "'reason', 'unverified_prediction_timestamp', 'legacy_status', status), "
        "authorization_snapshot = COALESCE(authorization_snapshot, '{}'::jsonb) || "
        "jsonb_build_object('authorization_invalidated', true) "
        "WHERE status IN ('pending','failed','uncertain') "
        "AND decision_id IN (SELECT id FROM _untrusted_prediction_authority)"
    ))
    op.execute(sa.text(
        "UPDATE automation_actions SET "
        "result = COALESCE(result, '{}'::jsonb) || jsonb_build_object(" 
        "'historical_authorization_invalidated', true, "
        "'reason', 'unverified_prediction_timestamp'), "
        "authorization_snapshot = COALESCE(authorization_snapshot, '{}'::jsonb) || "
        "jsonb_build_object('historical_authorization_invalidated', true) "
        "WHERE status = 'completed' "
        "AND decision_id IN (SELECT id FROM _untrusted_prediction_authority)"
    ))

    op.execute(sa.text(
        "INSERT INTO request_events "
        "(id, tenant_id, request_id, actor_user_id, event_type, event_data, created_at, "
        "previous_state, new_state, reason) "
        "SELECT gen_random_uuid(), r.tenant_id, r.id, NULL, "
        "'decision_authority_invalidated', "
        "jsonb_build_object('migration', 'a73e91c5d042', "
        "'reason', 'unverified_prediction_timestamp'), now(), r.status, 'in_review', "
        "'Decision evidence timestamp provenance is unverified' "
        "FROM business_requests r WHERE r.status IN ('approved','rejected') "
        "AND EXISTS (SELECT 1 FROM _untrusted_prediction_authority u "
        "WHERE u.tenant_id = r.tenant_id AND u.request_id = r.id)"
    ))
    op.execute(sa.text(
        "INSERT INTO audit_logs "
        "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
        "SELECT gen_random_uuid(), r.tenant_id, NULL, 'business_request', r.id, "
        "'request_returned_to_review_unverified_prediction_timestamp', "
        "jsonb_build_object('migration', 'a73e91c5d042', 'previous_status', r.status), now() "
        "FROM business_requests r WHERE r.status IN ('approved','rejected') "
        "AND EXISTS (SELECT 1 FROM _untrusted_prediction_authority u "
        "WHERE u.tenant_id = r.tenant_id AND u.request_id = r.id)"
    ))
    op.execute(sa.text(
        "UPDATE business_requests SET status = 'in_review', updated_at = now() "
        "WHERE status IN ('approved','rejected') AND EXISTS ("
        "SELECT 1 FROM _untrusted_prediction_authority u "
        "WHERE u.tenant_id = business_requests.tenant_id "
        "AND u.request_id = business_requests.id)"
    ))


def downgrade():
    raise RuntimeError(
        "Prediction timestamp provenance is authorization evidence. "
        "Restore a verified backup or use a forward migration; do not downgrade."
    )
