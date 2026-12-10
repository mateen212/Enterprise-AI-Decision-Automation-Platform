"""Invalidate unbound authority and require hashes for live authorization.

Revision ID: 9c4b2a1f7e60
Revises: 7a8b9c0d1e22
"""

from alembic import op
import sqlalchemy as sa


revision = "9c4b2a1f7e60"
down_revision = "7a8b9c0d1e22"
branch_labels = None
depends_on = None


INVALID = "payload_hash IS NULL OR payload_hash !~ '^[0-9a-f]{64}$'"


def upgrade():
    # Keep legacy evidence, but remove its ability to authorize future work.
    op.execute(sa.text(
        "INSERT INTO audit_logs "
        "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
        "SELECT gen_random_uuid(), tenant_id, NULL, 'decision', id, "
        "'legacy_decision_authority_revoked_unbound_payload', "
        "jsonb_build_object('authorization_status', authorization_status, "
        "'payload_hash', payload_hash, 'migration', '9c4b2a1f7e60'), now() "
        f"FROM decisions WHERE ({INVALID})"
    ))
    op.execute(sa.text(
        "UPDATE decisions SET authorization_status = 'revoked', "
        "revoked_at = COALESCE(revoked_at, now()) "
        f"WHERE authorization_status = 'authoritative' AND ({INVALID})"
    ))
    op.execute(sa.text(
        "UPDATE decisions SET payload_hash = NULL WHERE (" + INVALID + ")"
    ))
    op.execute(sa.text(
        "INSERT INTO audit_logs "
        "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
        "SELECT gen_random_uuid(), r.tenant_id, NULL, 'business_request', r.id, "
        "'legacy_request_returned_to_review_unbound_decision', "
        "jsonb_build_object('previous_status', r.status, 'new_status', 'in_review', "
        "'migration', '9c4b2a1f7e60'), now() FROM business_requests r "
        "WHERE r.status IN ('approved','rejected') AND EXISTS ("
        "SELECT 1 FROM decisions d WHERE d.tenant_id = r.tenant_id "
        "AND d.request_id = r.id AND d.authorization_status = 'revoked' "
        "AND d.payload_hash IS NULL)"
    ))
    op.execute(sa.text(
        "INSERT INTO request_events "
        "(id, tenant_id, request_id, actor_user_id, event_type, event_data, created_at, "
        "previous_state, new_state, reason) "
        "SELECT gen_random_uuid(), r.tenant_id, r.id, NULL, "
        "'decision_authority_invalidated', "
        "jsonb_build_object('reason', 'unbound_legacy_decision', 'migration', '9c4b2a1f7e60'), "
        "now(), r.status, 'in_review', 'Unbound legacy decision invalidated' "
        "FROM business_requests r WHERE r.status IN ('approved','rejected') AND EXISTS ("
        "SELECT 1 FROM decisions d WHERE d.tenant_id = r.tenant_id "
        "AND d.request_id = r.id AND d.authorization_status = 'revoked' "
        "AND d.payload_hash IS NULL)"
    ))
    op.execute(sa.text(
        "UPDATE business_requests SET status = 'in_review', updated_at = now() "
        "WHERE status IN ('approved','rejected') AND EXISTS ("
        "SELECT 1 FROM decisions d WHERE d.tenant_id = business_requests.tenant_id "
        "AND d.request_id = business_requests.id AND d.authorization_status = 'revoked' "
        "AND d.payload_hash IS NULL)"
    ))
    op.execute(sa.text(
        "INSERT INTO audit_logs "
        "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
        "SELECT gen_random_uuid(), tenant_id, NULL, 'approval_task', id, "
        "'legacy_approval_cancelled_unbound_payload', "
        "jsonb_build_object('status', status, 'payload_hash', payload_hash, "
        "'migration', '9c4b2a1f7e60'), now() FROM approval_tasks "
        "WHERE (" + INVALID + ")"
    ))
    op.execute(sa.text(
        "UPDATE approval_tasks SET status = 'cancelled', "
        "resolved_at = COALESCE(resolved_at, now()), "
        "comments = 'Cancelled by migration: payload binding was absent or invalid' "
        "WHERE status IN ('pending','assigned','escalated','approved') AND ("
        + INVALID + ")"
    ))
    op.execute(sa.text(
        "UPDATE approval_tasks SET payload_hash = NULL WHERE (" + INVALID + ")"
    ))
    op.execute(sa.text(
        "INSERT INTO audit_logs "
        "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
        "SELECT gen_random_uuid(), tenant_id, NULL, 'automation_action', id, "
        "'legacy_automation_cancelled_unbound_payload', "
        "jsonb_build_object('status', status, 'payload_hash', payload_hash, "
        "'result_preserved', true, 'migration', '9c4b2a1f7e60'), now() "
        "FROM automation_actions WHERE (" + INVALID + ")"
    ))
    op.execute(sa.text(
        "UPDATE automation_actions SET status = 'cancelled', "
        "result = result || jsonb_build_object(" 
        "'legacy_authorization_invalidated', true, 'legacy_status', status), "
        "authorization_snapshot = authorization_snapshot || jsonb_build_object(" 
        "'legacy_authorization_invalidated', true) "
        "WHERE status != 'cancelled' AND (" + INVALID + ")"
    ))
    op.execute(sa.text(
        "UPDATE automation_actions SET payload_hash = NULL WHERE (" + INVALID + ")"
    ))

    for name, table in (
        ("ck_decisions_payload_hash", "decisions"),
        ("ck_approval_tasks_payload_hash", "approval_tasks"),
        ("ck_automation_actions_payload_hash", "automation_actions"),
    ):
        op.drop_constraint(name, table, type_="check")

    op.create_check_constraint(
        "ck_decisions_payload_hash",
        "decisions",
        "(payload_hash IS NULL OR (length(payload_hash) = 64 AND payload_hash ~ '^[0-9a-f]{64}$')) "
        "AND (authorization_status != 'authoritative' OR payload_hash IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_approval_tasks_payload_hash",
        "approval_tasks",
        "(payload_hash IS NULL OR (length(payload_hash) = 64 AND payload_hash ~ '^[0-9a-f]{64}$')) "
        "AND (status NOT IN ('pending','assigned','escalated','approved') OR payload_hash IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_automation_actions_payload_hash",
        "automation_actions",
        "(payload_hash IS NULL OR (length(payload_hash) = 64 AND payload_hash ~ '^[0-9a-f]{64}$')) "
        "AND (status = 'cancelled' OR payload_hash IS NOT NULL)",
    )


def downgrade():
    for name, table in (
        ("ck_automation_actions_payload_hash", "automation_actions"),
        ("ck_approval_tasks_payload_hash", "approval_tasks"),
        ("ck_decisions_payload_hash", "decisions"),
    ):
        op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(
        "ck_decisions_payload_hash", "decisions",
        "payload_hash IS NULL OR length(payload_hash) = 64",
    )
    op.create_check_constraint(
        "ck_approval_tasks_payload_hash", "approval_tasks",
        "payload_hash IS NULL OR length(payload_hash) = 64",
    )
    op.create_check_constraint(
        "ck_automation_actions_payload_hash", "automation_actions",
        "payload_hash IS NULL OR length(payload_hash) = 64",
    )
