"""Revalidate prediction payload binding for authoritative decisions.

Revision ID: d5b4e0a7c91f
Revises: a73e91c5d042
"""

from types import SimpleNamespace
from uuid import UUID

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from backend.app.decisions.payload import canonical_decision_payload
from backend.app.decisions.service import _prediction_timestamp_is_valid


revision = "d5b4e0a7c91f"
down_revision = "a73e91c5d042"
branch_labels = None
depends_on = None


def _supported_authority(connection, decision, request_payload):
    evidence = decision["evidence_snapshot"]
    ml_evidence = evidence.get("ml_prediction") if isinstance(evidence, dict) else None
    prediction_id = ml_evidence.get("id") if isinstance(ml_evidence, dict) else None
    try:
        prediction_id = UUID(str(prediction_id))
        expected_payload_hash = canonical_decision_payload(request_payload)
    except (TypeError, ValueError, ArithmeticError):
        return False

    if decision["payload_hash"] != expected_payload_hash:
        return False

    prediction = sa.table(
        "ml_predictions",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("tenant_id", postgresql.UUID(as_uuid=True)),
        sa.column("request_id", postgresql.UUID(as_uuid=True)),
        sa.column("workflow_run_id", postgresql.UUID(as_uuid=True)),
        sa.column("payload_hash", sa.String()),
        sa.column("model_id", postgresql.UUID(as_uuid=True)),
        sa.column("prediction", sa.String()),
        sa.column("confidence", sa.Float()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("created_at_verified", sa.Boolean()),
        sa.column("created_at_provenance", sa.String()),
    )
    row = connection.execute(
        sa.select(prediction).where(
            prediction.c.id == prediction_id,
            prediction.c.tenant_id == decision["tenant_id"],
            prediction.c.request_id == decision["request_id"],
            prediction.c.workflow_run_id == decision["workflow_run_id"],
        )
    ).mappings().first()
    if row is None or row["payload_hash"] != expected_payload_hash:
        return False
    if row["prediction"] not in {"low", "elevated"}:
        return False
    if (
        isinstance(row["confidence"], bool)
        or not isinstance(row["confidence"], (int, float))
        or not 0 <= float(row["confidence"]) <= 1
    ):
        return False
    if not _prediction_timestamp_is_valid(SimpleNamespace(**row)):
        return False

    model = sa.table(
        "ml_models",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("tenant_id", postgresql.UUID(as_uuid=True)),
        sa.column("task_type", sa.String()),
        sa.column("status", sa.String()),
    )
    model_is_active = connection.execute(
        sa.select(model.c.id).where(
            model.c.id == row["model_id"],
            model.c.tenant_id == decision["tenant_id"],
            model.c.task_type == "purchase_risk",
            model.c.status == "active",
        )
    ).first()
    deployment = sa.table(
        "ml_model_deployments",
        sa.column("tenant_id", postgresql.UUID(as_uuid=True)),
        sa.column("task_type", sa.String()),
        sa.column("model_id", postgresql.UUID(as_uuid=True)),
    )
    is_deployed = connection.execute(
        sa.select(deployment.c.model_id).where(
            deployment.c.tenant_id == decision["tenant_id"],
            deployment.c.task_type == "purchase_risk",
            deployment.c.model_id == row["model_id"],
        )
    ).first()
    return model_is_active is not None and is_deployed is not None


def upgrade():
    connection = op.get_bind()
    decisions = sa.table(
        "decisions",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("tenant_id", postgresql.UUID(as_uuid=True)),
        sa.column("request_id", postgresql.UUID(as_uuid=True)),
        sa.column("workflow_run_id", postgresql.UUID(as_uuid=True)),
        sa.column("evidence_snapshot", postgresql.JSONB()),
        sa.column("payload_hash", sa.String()),
        sa.column("authorization_status", sa.String()),
    )
    requests = sa.table(
        "business_requests",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("tenant_id", postgresql.UUID(as_uuid=True)),
        sa.column("payload", postgresql.JSONB()),
    )
    rows = connection.execute(
        sa.select(
            decisions.c.id,
            decisions.c.tenant_id,
            decisions.c.request_id,
            decisions.c.workflow_run_id,
            decisions.c.evidence_snapshot,
            decisions.c.payload_hash,
            requests.c.payload.label("request_payload"),
        )
        .join(
            requests,
            sa.and_(
                requests.c.tenant_id == decisions.c.tenant_id,
                requests.c.id == decisions.c.request_id,
            ),
        )
        .where(decisions.c.authorization_status == "authoritative")
    ).mappings().all()

    invalid = [
        {
            "id": row["id"],
            "tenant_id": row["tenant_id"],
            "request_id": row["request_id"],
        }
        for row in rows
        if not _supported_authority(connection, row, row["request_payload"])
    ]

    op.execute(sa.text(
        "CREATE TEMP TABLE _invalid_prediction_payload_authority "
        "ON COMMIT DROP AS SELECT id, tenant_id, request_id "
        "FROM decisions WHERE false"
    ))
    if invalid:
        connection.execute(
            sa.text(
                "INSERT INTO _invalid_prediction_payload_authority "
                "(id, tenant_id, request_id) "
                "VALUES (:id, :tenant_id, :request_id)"
            ),
            invalid,
        )

    op.execute(sa.text(
        "INSERT INTO audit_logs "
        "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
        "SELECT gen_random_uuid(), d.tenant_id, NULL, 'decision', d.id, "
        "'decision_authority_invalidated_prediction_payload_binding', "
        "jsonb_build_object('migration', 'd5b4e0a7c91f', "
        "'reason', 'prediction_or_decision_payload_hash_missing_or_mismatched'), now() "
        "FROM decisions d JOIN _invalid_prediction_payload_authority i ON i.id = d.id "
        "WHERE d.authorization_status = 'authoritative'"
    ))
    op.execute(sa.text(
        "UPDATE decisions SET authorization_status = 'revoked', "
        "revoked_at = COALESCE(revoked_at, now()) "
        "WHERE authorization_status = 'authoritative' AND id IN "
        "(SELECT id FROM _invalid_prediction_payload_authority)"
    ))

    op.execute(sa.text(
        "INSERT INTO audit_logs "
        "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
        "SELECT gen_random_uuid(), a.tenant_id, NULL, 'approval_task', a.id, "
        "'approval_cancelled_invalid_prediction_payload_binding', "
        "jsonb_build_object('migration', 'd5b4e0a7c91f', 'previous_status', a.status), now() "
        "FROM approval_tasks a JOIN _invalid_prediction_payload_authority i "
        "ON i.id = a.decision_id "
        "WHERE a.status IN ('pending','assigned','escalated','approved')"
    ))
    op.execute(sa.text(
        "UPDATE approval_tasks SET status = 'cancelled', "
        "resolved_at = COALESCE(resolved_at, now()), "
        "comments = 'Cancelled: prediction payload binding is invalid' "
        "WHERE status IN ('pending','assigned','escalated','approved') "
        "AND decision_id IN (SELECT id FROM _invalid_prediction_payload_authority)"
    ))

    op.execute(sa.text(
        "INSERT INTO audit_logs "
        "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
        "SELECT gen_random_uuid(), a.tenant_id, NULL, 'automation_action', a.id, "
        "'automation_authority_invalidated_prediction_payload_binding', "
        "jsonb_build_object('migration', 'd5b4e0a7c91f', 'previous_status', a.status, "
        "'completed_action_preserved', (a.status = 'completed')), now() "
        "FROM automation_actions a JOIN _invalid_prediction_payload_authority i "
        "ON i.id = a.decision_id WHERE a.status != 'cancelled'"
    ))
    op.execute(sa.text(
        "UPDATE automation_actions SET status = 'cancelled', "
        "result = COALESCE(result, '{}'::jsonb) || jsonb_build_object(" 
        "'authorization_invalidated', true, 'reason', 'invalid_prediction_payload_binding', "
        "'legacy_status', status), "
        "authorization_snapshot = COALESCE(authorization_snapshot, '{}'::jsonb) || "
        "jsonb_build_object('authorization_invalidated', true) "
        "WHERE status IN ('pending','failed','uncertain') "
        "AND decision_id IN (SELECT id FROM _invalid_prediction_payload_authority)"
    ))
    op.execute(sa.text(
        "UPDATE automation_actions SET "
        "result = COALESCE(result, '{}'::jsonb) || jsonb_build_object(" 
        "'historical_authorization_invalidated', true, "
        "'reason', 'invalid_prediction_payload_binding'), "
        "authorization_snapshot = COALESCE(authorization_snapshot, '{}'::jsonb) || "
        "jsonb_build_object('historical_authorization_invalidated', true) "
        "WHERE status = 'completed' "
        "AND decision_id IN (SELECT id FROM _invalid_prediction_payload_authority)"
    ))

    op.execute(sa.text(
        "INSERT INTO request_events "
        "(id, tenant_id, request_id, actor_user_id, event_type, event_data, created_at, "
        "previous_state, new_state, reason) "
        "SELECT gen_random_uuid(), r.tenant_id, r.id, NULL, "
        "'decision_authority_invalidated', "
        "jsonb_build_object('migration', 'd5b4e0a7c91f', "
        "'reason', 'no_supported_authoritative_decision'), now(), r.status, 'in_review', "
        "'No authoritative decision remains after prediction payload validation' "
        "FROM business_requests r WHERE r.status IN ('approved','rejected') "
        "AND EXISTS (SELECT 1 FROM _invalid_prediction_payload_authority i "
        "WHERE i.tenant_id = r.tenant_id AND i.request_id = r.id) "
        "AND NOT EXISTS (SELECT 1 FROM decisions d "
        "WHERE d.tenant_id = r.tenant_id AND d.request_id = r.id "
        "AND d.authorization_status = 'authoritative')"
    ))
    op.execute(sa.text(
        "INSERT INTO audit_logs "
        "(id, tenant_id, actor_user_id, entity_type, entity_id, action, metadata, created_at) "
        "SELECT gen_random_uuid(), r.tenant_id, NULL, 'business_request', r.id, "
        "'request_returned_to_review_invalid_prediction_payload_binding', "
        "jsonb_build_object('migration', 'd5b4e0a7c91f', 'previous_status', r.status), now() "
        "FROM business_requests r WHERE r.status IN ('approved','rejected') "
        "AND EXISTS (SELECT 1 FROM _invalid_prediction_payload_authority i "
        "WHERE i.tenant_id = r.tenant_id AND i.request_id = r.id) "
        "AND NOT EXISTS (SELECT 1 FROM decisions d "
        "WHERE d.tenant_id = r.tenant_id AND d.request_id = r.id "
        "AND d.authorization_status = 'authoritative')"
    ))
    op.execute(sa.text(
        "UPDATE business_requests SET status = 'in_review', updated_at = now() "
        "WHERE status IN ('approved','rejected') AND EXISTS ("
        "SELECT 1 FROM _invalid_prediction_payload_authority i "
        "WHERE i.tenant_id = business_requests.tenant_id "
        "AND i.request_id = business_requests.id) "
        "AND NOT EXISTS (SELECT 1 FROM decisions d "
        "WHERE d.tenant_id = business_requests.tenant_id "
        "AND d.request_id = business_requests.id "
        "AND d.authorization_status = 'authoritative')"
    ))


def downgrade():
    raise RuntimeError(
        "Decision authority invalidation is forward-only. "
        "Restore a verified backup or use a forward migration; do not downgrade."
    )
