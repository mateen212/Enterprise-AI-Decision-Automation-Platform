from datetime import datetime, timedelta, timezone
import os
from types import SimpleNamespace
from urllib.parse import urlparse
from uuid import uuid4

from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from backend.app.decisions.payload import canonical_decision_payload
from backend.app.models import (
    ApprovalTask,
    AuditLog,
    AutomationAction,
    BusinessRequest,
    Decision,
    MLModel,
    MLModelDeployment,
    MLPrediction,
    RequestEvent,
    Tenant,
    User,
    WorkflowRun,
)
from backend.migrations.versions import (
    d5b4e0a7c91f_decision_prediction_payload_binding as migration,
)


@pytest.fixture
def migration_db():
    value = os.environ.get("M3_TEST_DATABASE_URL")
    if not value:
        pytest.skip("M3_TEST_DATABASE_URL must point to an isolated PostgreSQL test database")
    parsed = urlparse(value)
    if (
        parsed.path.lstrip("/") != "m3_test"
        or not (parsed.hostname or "").startswith("m3-postgres-test-")
    ):
        pytest.fail(
            "Refusing PostgreSQL test target; it must use the dedicated m3_test "
            "database and isolated m3-postgres-test hostname"
        )
    engine = create_engine(value.replace("postgresql+psycopg://", "postgresql://", 1))
    connection = engine.connect()
    transaction = connection.begin()
    current = connection.exec_driver_sql(
        "SELECT version_num FROM alembic_version"
    ).scalar_one()
    if current not in {"a73e91c5d042", "d5b4e0a7c91f", "f11a10d4f221", "ab37d921c450", "c1e93ab7420f", "d2471c9e83aa"}:
        transaction.rollback()
        connection.close()
        engine.dispose()
        pytest.fail("Disposable PostgreSQL test database must be at a compatible migration revision")
    db = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield db, connection
    finally:
        db.close()
        transaction.rollback()
        connection.close()
        engine.dispose()


def _make_run(db, tenant_id, request_id, user_id, key):
    run = WorkflowRun(
        tenant_id=tenant_id,
        request_id=request_id,
        workflow_type="purchase_request",
        status="ready_for_decision",
        created_by=user_id,
        idempotency_key=key,
        metadata_json={"workflow_version": "1.0"},
    )
    db.add(run)
    db.flush()
    return run


def _make_context(db):
    tenant_id = uuid4()
    user_id = uuid4()
    model_id = uuid4()
    payload = {
        "title": "Laptop",
        "description": "Replacement laptop",
        "amount": 1250.0,
        "currency": "USD",
        "optional": None,
        "extra": {"precision": 12.5000, "tag": "audit"},
    }
    db.add(Tenant(id=tenant_id, name=f"Migration test {tenant_id}", status="active"))
    db.add(User(
        id=user_id,
        tenant_id=tenant_id,
        email=f"{user_id}@example.test",
        password_hash="test-only",
        status="active",
    ))
    db.flush()
    request = BusinessRequest(
        tenant_id=tenant_id,
        submitted_by=user_id,
        request_type="purchase_request",
        status="in_review",
        payload=payload,
    )
    db.add(request)
    db.flush()
    run = _make_run(db, tenant_id, request.id, user_id, f"migration:{uuid4()}")
    model = MLModel(
        id=model_id,
        tenant_id=tenant_id,
        task_type="purchase_risk",
        model_name="migration-test",
        version="v1",
        status="active",
        artifact_key=f"{tenant_id}/{model_id.hex}.joblib",
    )
    db.add(model)
    db.add(MLModelDeployment(
        tenant_id=tenant_id,
        task_type="purchase_risk",
        model_id=model_id,
    ))
    db.flush()
    return SimpleNamespace(
        tenant_id=tenant_id,
        user_id=user_id,
        request=request,
        run=run,
        model=model,
    )


def _add_prediction(db, context, *, payload_hash=None, timestamp_mode="trusted"):
    now = datetime.now(timezone.utc)
    timestamp = {
        "trusted": (True, "application_prediction", now),
        "unverified": (False, "unknown", now),
        "stale": (True, "application_prediction", now - timedelta(days=3650)),
        "future": (True, "application_prediction", now + timedelta(days=3650)),
    }[timestamp_mode]
    prediction = MLPrediction(
        tenant_id=context.tenant_id,
        request_id=context.request.id,
        workflow_run_id=context.run.id,
        payload_hash=(
            canonical_decision_payload(context.request.payload)
            if payload_hash == "correct"
            else payload_hash
        ),
        model_id=context.model.id,
        prediction="low",
        confidence=0.97,
        features_summary={"amount": 1250},
        created_at=timestamp[2],
        created_at_verified=timestamp[0],
        created_at_provenance=timestamp[1],
    )
    db.add(prediction)
    db.flush()
    return prediction


def _add_decision_and_dependents(
    db,
    context,
    prediction_id,
    *,
    request_status="in_review",
    automation_status="pending",
):
    request = context.request
    request.status = request_status
    payload_hash = canonical_decision_payload(request.payload)
    decision = Decision(
        tenant_id=context.tenant_id,
        request_id=request.id,
        workflow_run_id=context.run.id,
        outcome="requires_human_review",
        rule_version="v1",
        explanation="Migration fixture",
        decided_at=datetime.now(timezone.utc),
        policy_snapshot={"rules": {"approval_roles": ["approver"]}},
        evidence_snapshot={"ml_prediction": {"id": str(prediction_id)}},
        payload_hash=payload_hash,
        authorization_status="authoritative",
    )
    db.add(decision)
    db.flush()
    approval = ApprovalTask(
        tenant_id=context.tenant_id,
        request_id=request.id,
        decision_id=decision.id,
        status="pending",
        payload_hash=payload_hash,
        created_at=datetime.now(timezone.utc),
    )
    db.add(approval)
    action = AutomationAction(
        tenant_id=context.tenant_id,
        request_id=request.id,
        decision_id=decision.id,
        action_type="mock_purchase_order",
        idempotency_key=f"migration:{uuid4()}",
        status=automation_status,
        result={"purchase_order_id": "PO-HISTORY"} if automation_status == "completed" else {},
        workflow_run_id=context.run.id,
        payload_hash=payload_hash,
        authorization_snapshot={"payload_hash": payload_hash},
    )
    db.add(action)
    db.flush()
    return decision, approval, action


def _run_migration(db, connection):
    db.flush()
    with Operations.context(MigrationContext.configure(connection)):
        migration.upgrade()
    db.expire_all()


def test_migration_preserves_matching_trusted_prediction_and_pending_approval(migration_db):
    db, connection = migration_db
    context = _make_context(db)
    prediction = _add_prediction(db, context, payload_hash="correct")
    decision, approval, _ = _add_decision_and_dependents(db, context, prediction.id)

    _run_migration(db, connection)

    assert db.get(Decision, decision.id).authorization_status == "authoritative"
    assert db.get(ApprovalTask, approval.id).status == "pending"
    assert db.scalar(
        select(func.count()).select_from(AuditLog).where(
            AuditLog.entity_type == "decision",
            AuditLog.entity_id == decision.id,
            AuditLog.action == "decision_authority_invalidated_prediction_payload_binding",
        )
    ) == 0


@pytest.mark.parametrize(
    ("case", "expected_action_status", "request_status"),
    [
        ("mismatched_hash", "completed", "approved"),
        ("null_hash", "failed", "in_review"),
        ("other_tenant", "uncertain", "in_review"),
        ("other_request", "pending", "in_review"),
        ("other_workflow", "failed", "in_review"),
        ("unverified_timestamp", "pending", "in_review"),
        ("stale_timestamp", "uncertain", "in_review"),
        ("future_timestamp", "failed", "in_review"),
    ],
)
def test_migration_revokes_decision_when_prediction_binding_is_invalid(
    migration_db, case, expected_action_status, request_status,
):
    db, connection = migration_db
    context = _make_context(db)
    prediction_context = context
    prediction_kwargs = {"payload_hash": "correct"}

    if case == "mismatched_hash":
        prediction_kwargs["payload_hash"] = "0" * 64
    elif case == "null_hash":
        prediction_kwargs["payload_hash"] = None
    elif case == "other_tenant":
        prediction_context = _make_context(db)
    elif case == "other_request":
        request = BusinessRequest(
            tenant_id=context.tenant_id,
            submitted_by=context.user_id,
            request_type="purchase_request",
            status="in_review",
            payload=dict(context.request.payload),
        )
        db.add(request)
        db.flush()
        prediction_context = SimpleNamespace(
            tenant_id=context.tenant_id,
            request=request,
            run=_make_run(
                db, context.tenant_id, request.id, context.user_id,
                f"other-request:{uuid4()}",
            ),
            model=context.model,
        )
    elif case == "other_workflow":
        prediction_context = SimpleNamespace(
            tenant_id=context.tenant_id,
            request=context.request,
            run=_make_run(
                db, context.tenant_id, context.request.id, context.user_id,
                f"other-workflow:{uuid4()}",
            ),
            model=context.model,
        )
    elif case == "unverified_timestamp":
        prediction_kwargs["timestamp_mode"] = "unverified"
    elif case == "stale_timestamp":
        prediction_kwargs["timestamp_mode"] = "stale"
    elif case == "future_timestamp":
        prediction_kwargs["timestamp_mode"] = "future"

    prediction = _add_prediction(db, prediction_context, **prediction_kwargs)
    decision, approval, action = _add_decision_and_dependents(
        db,
        context,
        prediction.id,
        request_status=request_status,
        automation_status=expected_action_status,
    )

    _run_migration(db, connection)

    assert db.get(Decision, decision.id).authorization_status == "revoked"
    assert db.get(ApprovalTask, approval.id).status == "cancelled"
    expected_persisted_action_status = (
        "completed" if expected_action_status == "completed" else "cancelled"
    )
    assert db.get(AutomationAction, action.id).status == expected_persisted_action_status
    if expected_action_status == "completed":
        result = db.get(AutomationAction, action.id).result
        assert result["purchase_order_id"] == "PO-HISTORY"
        assert result["historical_authorization_invalidated"] is True
    else:
        assert db.get(AutomationAction, action.id).result["authorization_invalidated"] is True

    expected_request_status = "in_review" if request_status == "approved" else request_status
    assert db.get(BusinessRequest, context.request.id).status == expected_request_status
    assert db.scalar(
        select(func.count()).select_from(AuditLog).where(
            AuditLog.entity_type == "decision",
            AuditLog.entity_id == decision.id,
            AuditLog.action == "decision_authority_invalidated_prediction_payload_binding",
        )
    ) == 1
    assert db.scalar(
        select(func.count()).select_from(AuditLog).where(
            AuditLog.entity_type == "approval_task",
            AuditLog.entity_id == approval.id,
            AuditLog.action == "approval_cancelled_invalid_prediction_payload_binding",
        )
    ) == 1
    assert db.scalar(
        select(func.count()).select_from(AuditLog).where(
            AuditLog.entity_type == "automation_action",
            AuditLog.entity_id == action.id,
            AuditLog.action == "automation_authority_invalidated_prediction_payload_binding",
        )
    ) == 1
    if request_status == "approved":
        assert db.scalar(
            select(func.count()).select_from(RequestEvent).where(
                RequestEvent.request_id == context.request.id,
                RequestEvent.event_type == "decision_authority_invalidated",
            )
        ) == 1
        assert db.scalar(
            select(func.count()).select_from(AuditLog).where(
                AuditLog.entity_type == "business_request",
                AuditLog.entity_id == context.request.id,
                AuditLog.action == "request_returned_to_review_invalid_prediction_payload_binding",
            )
        ) == 1


def test_migration_downgrade_is_blocked():
    with pytest.raises(RuntimeError, match="forward-only"):
        migration.downgrade()

