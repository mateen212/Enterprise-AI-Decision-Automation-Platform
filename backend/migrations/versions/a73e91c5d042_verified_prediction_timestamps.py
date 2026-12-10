"""Track prediction timestamp provenance and invalidate unverifiable authority.

Adds a nullable prediction payload hash and default-unverified timestamp fields.
Existing predictions retain their original timestamp values but are labeled
unverified. The migration invalidates authoritative decisions unless their
evidence snapshot names a prediction that is verified and matches the decision's
tenant, request, and workflow. Missing or malformed evidence fails closed.
Invalidated decisions have active approvals cancelled, retryable automation
cancelled, completed automation marked historically invalidated without result
deletion, and finalized requests returned to review. PostgreSQL JSONB,
gen_random_uuid(), and existing tenant-scoped audit/request-event foreign keys
are assumed. Downgrade is intentionally blocked; recovery requires a verified
backup or a forward migration.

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
        "ON COMMIT DROP AS SELECT id, tenant_id, request_id, authorization_status "
        "AS prior_authorization_status FROM decisions d "
        "WHERE authorization_status IN ('revoked','superseded') OR "
        "(authorization_status = 'authoritative' AND NOT EXISTS (SELECT 1 FROM ml_predictions p "
        "WHERE p.id::text = d.evidence_snapshot #>> '{ml_prediction,id}' "
        "AND p.tenant_id = d.tenant_id AND p.request_id = d.request_id "
        "AND p.workflow_run_id = d.workflow_run_id "
        "AND p.created_at_verified IS TRUE AND p.created_at IS NOT NULL "
        "AND p.created_at_provenance = 'application_prediction'))"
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
        "'decision_authority_invalidated_unverified_prediction_timestamp', "
        "jsonb_build_object('migration', 'a73e91c5d042', "
        "'reason', 'historical_prediction_timestamp_provenance_unavailable', "
        "'previous_authorization_status', d.authorization_status), now() "
        "FROM decisions d JOIN _untrusted_prediction_authority u ON u.id = d.id "
        "WHERE u.prior_authorization_status = 'authoritative'"
    ))
    op.execute(sa.text(
        "UPDATE decisions SET authorization_status = 'revoked', "
        "revoked_at = COALESCE(revoked_at, now()) "
        "WHERE authorization_status = 'authoritative' AND id IN "
        "(SELECT id FROM _untrusted_prediction_authority)"
    ))

    op.execute(sa.text(
        "INSERT INTO audit_logs "
        "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
        "SELECT gen_random_uuid(), a.tenant_id, NULL, 'approval_task', a.id, "
        "'approval_cancelled_invalid_decision_authority', "
        "jsonb_build_object('migration', 'a73e91c5d042', 'previous_status', a.status, "
        "'decision_authorization_status', u.prior_authorization_status), now() "
        "FROM approval_tasks a JOIN _untrusted_prediction_authority u "
        "ON u.id = a.decision_id "
        "WHERE a.status IN ('pending','assigned','escalated','approved')"
    ))
    op.execute(sa.text(
        "UPDATE approval_tasks SET status = 'cancelled', "
        "resolved_at = COALESCE(resolved_at, now()), "
        "comments = 'Cancelled: underlying decision authority is invalid' "
        "WHERE status IN ('pending','assigned','escalated','approved') "
        "AND decision_id IN (SELECT id FROM _untrusted_prediction_authority)"
    ))

    op.execute(sa.text(
        "INSERT INTO audit_logs "
        "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
        "SELECT gen_random_uuid(), a.tenant_id, NULL, 'automation_action', a.id, "
        "'automation_authority_invalidated_untrusted_decision', "
        "jsonb_build_object('migration', 'a73e91c5d042', 'previous_status', a.status, "
        "'completed_action_preserved', (a.status = 'completed'), "
        "'decision_authorization_status', u.prior_authorization_status), now() "
        "FROM automation_actions a JOIN _untrusted_prediction_authority u "
        "ON u.id = a.decision_id WHERE a.status != 'cancelled'"
    ))
    op.execute(sa.text(
        "UPDATE automation_actions SET status = 'cancelled', "
        "result = COALESCE(result, '{}'::jsonb) || jsonb_build_object(" 
        "'authorization_invalidated', true, "
        "'reason', 'unsupported_decision_authority', 'legacy_status', status), "
        "authorization_snapshot = COALESCE(authorization_snapshot, '{}'::jsonb) || "
        "jsonb_build_object('authorization_invalidated', true) "
        "WHERE status IN ('pending','failed','uncertain') "
        "AND decision_id IN (SELECT id FROM _untrusted_prediction_authority)"
    ))
    op.execute(sa.text(
        "UPDATE automation_actions SET "
        "result = COALESCE(result, '{}'::jsonb) || jsonb_build_object(" 
        "'historical_authorization_invalidated', true, "
        "'reason', 'unsupported_decision_authority'), "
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
        "'reason', 'no_supported_authoritative_decision'), now(), r.status, 'in_review', "
        "'No supported authoritative decision remains after evidence validation' "
        "FROM business_requests r WHERE r.status IN ('approved','rejected') "
        "AND EXISTS (SELECT 1 FROM _untrusted_prediction_authority u "
        "WHERE u.tenant_id = r.tenant_id AND u.request_id = r.id "
        ") AND NOT EXISTS (SELECT 1 FROM decisions d "
        "WHERE d.tenant_id = r.tenant_id AND d.request_id = r.id "
        "AND d.authorization_status = 'authoritative')"
    ))
    op.execute(sa.text(
        "INSERT INTO audit_logs "
        "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
        "SELECT gen_random_uuid(), r.tenant_id, NULL, 'business_request', r.id, "
        "'request_returned_to_review_unsupported_decision_authority', "
        "jsonb_build_object('migration', 'a73e91c5d042', 'previous_status', r.status), now() "
        "FROM business_requests r WHERE r.status IN ('approved','rejected') "
        "AND EXISTS (SELECT 1 FROM _untrusted_prediction_authority u "
        "WHERE u.tenant_id = r.tenant_id AND u.request_id = r.id) "
        "AND NOT EXISTS (SELECT 1 FROM decisions d "
        "WHERE d.tenant_id = r.tenant_id AND d.request_id = r.id "
        "AND d.authorization_status = 'authoritative')"
    ))
    op.execute(sa.text(
        "UPDATE business_requests SET status = 'in_review', updated_at = now() "
        "WHERE status IN ('approved','rejected') AND EXISTS ("
        "SELECT 1 FROM _untrusted_prediction_authority u "
        "WHERE u.tenant_id = business_requests.tenant_id "
        "AND u.request_id = business_requests.id) "
        "AND NOT EXISTS (SELECT 1 FROM decisions d "
        "WHERE d.tenant_id = business_requests.tenant_id "
        "AND d.request_id = business_requests.id "
        "AND d.authorization_status = 'authoritative')"
    ))


def downgrade():
    raise RuntimeError(
        "Prediction timestamp provenance is authorization evidence. "
        "Restore a verified backup or use a forward migration; do not downgrade."
    )
