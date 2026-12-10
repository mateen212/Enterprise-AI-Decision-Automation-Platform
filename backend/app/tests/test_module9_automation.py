from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
import os
from urllib.parse import urlparse
from uuid import uuid4

import pytest
from backend.app.decisions.payload import canonical_decision_payload
from sqlalchemy import MetaData, Table, create_engine, delete, select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.automation.mock_purchase_order import (
    ACTION_TYPE,
    ActionConflict,
    ActionForbidden,
    MockPurchaseOrderAdapter,
    execute_mock_purchase_order,
    reconcile_mock_purchase_order,
)
from backend.app.db.base import Base
from backend.app.models import (
    ApprovalTask,
    AutomationAction,
    BusinessRequest,
    Decision,
    MLModel,
    MLModelDeployment,
    MLPrediction,
    Policy,
    Role,
    UserRole,
    RequestStatus,
    Tenant,
    User,
    WorkflowRun,
)


@pytest.fixture
def automation_db():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = session_factory()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def create_action_context(db, *, decision_outcome="approved"):
    tenant_id = uuid4()
    user_id = uuid4()
    db.add(Tenant(id=tenant_id, name=f"Tenant {tenant_id}", status="active"))
    db.add(
        User(
            id=user_id,
            tenant_id=tenant_id,
            email=f"{user_id}@example.test",
            password_hash="test-only",
            status="active",
        )
    )
    admin_role = db.scalar(select(Role).where(Role.name == "admin"))
    if admin_role is None:
        admin_role = Role(name="admin")
        db.add(admin_role)
        db.flush()
    db.add(
        UserRole(
            tenant_id=tenant_id,
            user_id=user_id,
            role_id=admin_role.id,
        )
    )
    db.flush()
    request = BusinessRequest(
        tenant_id=tenant_id,
        submitted_by=user_id,
        request_type="purchase_request",
        status=(
            RequestStatus.APPROVED.value
            if decision_outcome == "approved"
            else RequestStatus.IN_REVIEW.value
        ),
        payload={
            "title": "Laptop",
            "description": "Replacement laptop",
            "amount": 400,
            "currency": "USD",
            "vendor": "Example Vendor",
        },
    )
    db.add(request)
    db.flush()
    run = WorkflowRun(
        tenant_id=tenant_id,
        request_id=request.id,
        workflow_type="purchase_request",
        status="ready_for_decision",
        created_by=user_id,
        idempotency_key=f"purchase-request:{request.id}",
        metadata_json={"workflow_version": "1.0"},
    )
    db.add(run)
    db.flush()
    model_id = uuid4()
    db.add(MLModel(
        id=model_id, tenant_id=tenant_id, task_type="purchase_risk",
        model_name="test", version="v1", status="active",
        artifact_key=f"{tenant_id}/{model_id.hex}.joblib",
    ))
    db.flush()
    db.add(MLModelDeployment(
        tenant_id=tenant_id, task_type="purchase_risk", model_id=model_id,
    ))
    db.add(MLPrediction(
        tenant_id=tenant_id, request_id=request.id, workflow_run_id=run.id,
        payload_hash=canonical_decision_payload(request.payload),
        model_id=model_id, prediction="low", confidence=0.95,
        features_summary={"amount": request.payload["amount"]},
        created_at=datetime.now(timezone.utc), created_at_verified=True,
        created_at_provenance="application_prediction",
    ))
    rules = {
        "auto_approve_limit": 5000.0,
        "human_review_above": 8000.0,
        "require_human_review_for_elevated_risk": True,
        "reject_policy_conflicts": True,
        "approval_due_hours": 72,
        "approval_roles": ["admin", "approver"],
    }
    policy = Policy(
        tenant_id=tenant_id,
        policy_type="purchase_request",
        version="v1",
        rules=rules,
        active=True,
        effective_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    db.add(policy)
    db.flush()
    payload_hash = __import__(
        "backend.app.decisions.payload",
        fromlist=["canonical_decision_payload"],
    ).canonical_decision_payload(request.payload)
    decision = Decision(
        tenant_id=tenant_id,
        request_id=request.id,
        workflow_run_id=run.id,
        outcome=decision_outcome,
        rule_version="v1",
        explanation="Test decision",
        policy_id=policy.id,
        policy_version=policy.version,
        policy_snapshot={"id": str(policy.id), "version": "v1", "rules": rules},
        evidence_snapshot={"workflow_id": str(run.id), "request_id": str(request.id)},
        authorization_status="authoritative",
        payload_hash=payload_hash,
    )
    db.add(decision)
    db.flush()
    if decision_outcome in {"requires_human_review", "held"}:
        db.add(
            ApprovalTask(
                tenant_id=tenant_id,
                request_id=request.id,
                decision_id=decision.id,
                assigned_to=None,
                status="pending",
                comments=None,
                due_date=datetime.now(timezone.utc) + timedelta(hours=72),
                payload_hash=payload_hash,
            )
        )
    db.commit()
    return tenant_id, user_id, request, decision


def test_payload_change_before_first_execution_is_rejected(automation_db):
    tenant_id, user_id, request, decision = create_action_context(automation_db)
    request.payload = {**request.payload, "amount": 900}
    automation_db.commit()
    with pytest.raises(ActionForbidden, match="payload changed"):
        execute_mock_purchase_order(
            automation_db,
            tenant_id,
            request.id,
            user_id,
            decision_id=decision.id,
        )


def test_custom_payload_change_before_execution_is_rejected(automation_db):
    tenant_id, user_id, request, decision = create_action_context(automation_db)
    request.payload = {**request.payload, "cost_center": "CC-42"}
    automation_db.commit()
    with pytest.raises(ActionForbidden, match="payload changed"):
        execute_mock_purchase_order(
            automation_db, tenant_id, request.id, user_id, decision_id=decision.id
        )


def test_automation_rejects_missing_or_malformed_decision_hash(automation_db):
    tenant_id, user_id, request, decision = create_action_context(automation_db)
    decision.payload_hash = "z" * 64
    with pytest.raises(ActionForbidden, match="not bound"):
        execute_mock_purchase_order(
            automation_db, tenant_id, request.id, user_id, decision_id=decision.id
        )


def test_database_rejects_pending_automation_action_without_hash(automation_db):
    tenant_id, _, request, decision = create_action_context(automation_db)
    automation_db.add(AutomationAction(
        tenant_id=tenant_id, request_id=request.id, decision_id=decision.id,
        action_type=ACTION_TYPE, idempotency_key=f"unbound-{uuid4()}",
        status="pending", result={}, payload_hash=None,
    ))
    with pytest.raises(IntegrityError):
        automation_db.flush()
    automation_db.rollback()


def test_postgres_hash_constraints_reject_missing_and_non_hex_hashes(
    postgres_automation_db,
):
    session_factory, cleanup_ids = postgres_automation_db
    tenant_id, user_id, request_id, decision_id = create_postgres_action_context(
        session_factory, cleanup_ids, "Hash constraints"
    )
    with session_factory() as db:
        decision = db.get(Decision, decision_id)
        approval = ApprovalTask(
            tenant_id=tenant_id,
            request_id=request_id,
            decision_id=decision_id,
            status="pending",
            payload_hash=decision.payload_hash,
        )
        action = AutomationAction(
            tenant_id=tenant_id,
            request_id=request_id,
            decision_id=decision_id,
            action_type=ACTION_TYPE,
            idempotency_key=f"hash-check:{uuid4()}",
            status="pending",
            result={},
            payload_hash=decision.payload_hash,
            authorization_snapshot={},
        )
        db.add_all([approval, action])
        db.commit()
        approval_id, action_id = approval.id, action.id

    for model, row_id in (
        (Decision, decision_id), (ApprovalTask, approval_id),
        (AutomationAction, action_id),
    ):
        for invalid_hash in (None, "z" * 64):
            with session_factory() as db:
                with pytest.raises(IntegrityError):
                    db.execute(
                        model.__table__.update()
                        .where(model.id == row_id)
                        .values(payload_hash=invalid_hash)
                    )
                    db.commit()
                db.rollback()


@pytest.mark.parametrize(
    "mutated",
    [
        {"custom_field": "value"},
        {"amount": 401},
        {"currency": "EUR"},
        {"vendor": "Other"},
        {"items": [{"description": "Different", "quantity": 1}]},
        {"quantities": [2]},
        {"department": "Finance"},
        {"budget": {"code": "B-2"}},
        {"title": "Other"},
        {"category": "hardware"},
        {"description": "Other"},
        {"custom": {"nested": [None, {"x": 2}]}},
    ],
)
def test_canonical_hash_covers_all_payload_fields(mutated):
    original = {
        "title": "Laptop", "description": "Replacement", "amount": 400,
        "currency": "USD", "vendor": "Example", "items": [],
        "quantities": [], "department": "IT", "budget": {"code": "B-1"},
        "category": "equipment", "custom_field": "old",
        "custom": {"nested": [None, {"x": 1}]},
    }
    changed = {**original, **mutated}
    assert canonical_decision_payload(changed) != canonical_decision_payload(original)


def test_canonical_payload_numeric_and_null_rules():
    assert canonical_decision_payload({"amount": 1}) == canonical_decision_payload(
        {"amount": 1.0}
    )
    assert canonical_decision_payload({"amount": 0}) == canonical_decision_payload(
        {"amount": -0.0}
    )
    assert canonical_decision_payload({"field": None}) != canonical_decision_payload({})
    with pytest.raises(ValueError, match="finite"):
        canonical_decision_payload({"nested": [float("nan")]})


def test_mock_purchase_order_is_authorized_and_idempotent(automation_db):
    tenant_id, user_id, request, decision = create_action_context(automation_db)
    action, created = execute_mock_purchase_order(
        automation_db,
        tenant_id,
        request.id,
        user_id,
        decision_id=decision.id,
    )
    repeat, repeat_created = execute_mock_purchase_order(
        automation_db,
        tenant_id,
        request.id,
        user_id,
        decision_id=decision.id,
    )
    assert created is True
    assert repeat_created is False
    assert repeat.id == action.id
    assert action.status == "completed"
    assert action.result["provider"] == "mock"
    assert action.result["live_external_action"] is False
    assert automation_db.scalar(
        select(AutomationAction.id).where(
            AutomationAction.tenant_id == tenant_id,
            AutomationAction.request_id == request.id,
            AutomationAction.action_type == ACTION_TYPE,
        )
    ) == action.id

    changed_request_payload = dict(request.payload)
    changed_request_payload["amount"] = 999
    request.payload = changed_request_payload
    automation_db.commit()
    with pytest.raises(ActionForbidden, match="payload changed"):
        execute_mock_purchase_order(
            automation_db,
            tenant_id,
            request.id,
            user_id,
            decision_id=decision.id,
            idempotency_key=action.idempotency_key,
        )


def test_automation_rechecks_prediction_freshness(automation_db):
    tenant_id, user_id, request, decision = create_action_context(automation_db)
    prediction = automation_db.scalar(select(MLPrediction).where(
        MLPrediction.tenant_id == tenant_id,
        MLPrediction.request_id == request.id,
    ))
    prediction.created_at = datetime.now(timezone.utc) - timedelta(hours=25)
    automation_db.commit()
    with pytest.raises(ActionForbidden, match="stale"):
        execute_mock_purchase_order(
            automation_db, tenant_id, request.id, user_id, decision_id=decision.id,
        )


def test_revoked_decision_cannot_execute_automation(automation_db):
    tenant_id, user_id, request, decision = create_action_context(automation_db)
    decision.authorization_status = "revoked"
    automation_db.commit()
    with pytest.raises(ActionForbidden, match="revoked or superseded"):
        execute_mock_purchase_order(
            automation_db, tenant_id, request.id, user_id, decision_id=decision.id,
        )


def test_unapproved_and_cross_tenant_actions_fail_closed(automation_db):
    tenant_id, user_id, request, decision = create_action_context(
        automation_db,
        decision_outcome="rejected",
    )
    with pytest.raises(ActionForbidden, match="not approved"):
        execute_mock_purchase_order(
            automation_db,
            tenant_id,
            request.id,
            user_id,
            decision_id=decision.id,
        )
    from backend.app.automation.mock_purchase_order import ActionNotFound

    with pytest.raises(ActionForbidden, match="inactive"):
        execute_mock_purchase_order(
            automation_db,
            uuid4(),
            request.id,
            user_id,
        )


def test_human_approval_is_required_before_execution(automation_db):
    tenant_id, user_id, request, decision = create_action_context(
        automation_db,
        decision_outcome="requires_human_review",
    )
    with pytest.raises(ActionForbidden, match="not approved"):
        execute_mock_purchase_order(
            automation_db,
            tenant_id,
            request.id,
            user_id,
            decision_id=decision.id,
        )
    approval = automation_db.scalar(
        select(ApprovalTask).where(
            ApprovalTask.tenant_id == tenant_id,
            ApprovalTask.decision_id == decision.id,
        )
    )
    approval.status = "approved"
    approval.resolved_at = datetime.now(timezone.utc)
    approver_id = uuid4()
    automation_db.add(
        User(
            id=approver_id,
            tenant_id=tenant_id,
            email=f"{approver_id}@example.test",
            password_hash="test-only",
            status="active",
        )
    )
    role = Role(name="approver")
    automation_db.add(role)
    automation_db.flush()
    automation_db.add(
        UserRole(
            tenant_id=tenant_id,
            user_id=approver_id,
            role_id=role.id,
        )
    )
    approval.decision_actor_id = approver_id
    automation_db.commit()
    request.status = "approved"
    automation_db.commit()
    action, created = execute_mock_purchase_order(
        automation_db,
        tenant_id,
        request.id,
        user_id,
        decision_id=decision.id,
    )
    assert created is True
    assert action.status == "completed"


def test_direct_service_rejects_inactive_user_or_tenant(automation_db):
    tenant_id, user_id, request, decision = create_action_context(automation_db)
    user = automation_db.get(User, user_id)
    user.status = "disabled"
    automation_db.commit()
    with pytest.raises(ActionForbidden, match="inactive"):
        execute_mock_purchase_order(
            automation_db,
            tenant_id,
            request.id,
            user_id,
            decision_id=decision.id,
        )

    user.status = "active"
    tenant = automation_db.get(Tenant, tenant_id)
    tenant.status = "disabled"
    automation_db.commit()
    with pytest.raises(ActionForbidden, match="inactive"):
        execute_mock_purchase_order(
            automation_db,
            tenant_id,
            request.id,
            user_id,
            decision_id=decision.id,
        )


def test_direct_service_rejects_actor_without_admin_role(automation_db):
    tenant_id, user_id, request, decision = create_action_context(automation_db)
    automation_db.execute(
        delete(UserRole).where(
            UserRole.tenant_id == tenant_id,
            UserRole.user_id == user_id,
        )
    )
    automation_db.commit()
    with pytest.raises(ActionForbidden, match="admin role"):
        execute_mock_purchase_order(
            automation_db,
            tenant_id,
            request.id,
            user_id,
            decision_id=decision.id,
        )


def test_cancelled_and_rejected_requests_cannot_execute(automation_db):
    for rejected_status in ("cancelled", "rejected", "submitted", "in_review"):
        tenant_id, user_id, request, decision = create_action_context(automation_db)
        request.status = rejected_status
        automation_db.commit()
        with pytest.raises(ActionForbidden, match="not approved"):
            execute_mock_purchase_order(
                automation_db,
                tenant_id,
                request.id,
                user_id,
                decision_id=decision.id,
            )


def test_approval_role_revocation_blocks_execution(automation_db):
    tenant_id, user_id, request, decision = create_action_context(
        automation_db,
        decision_outcome="requires_human_review",
    )
    approver_id = uuid4()
    automation_db.add(
        User(
            id=approver_id,
            tenant_id=tenant_id,
            email=f"{approver_id}@example.test",
            password_hash="test-only",
            status="active",
        )
    )
    role = Role(name="approver")
    automation_db.add(role)
    automation_db.flush()
    user_role = UserRole(
        tenant_id=tenant_id,
        user_id=approver_id,
        role_id=role.id,
    )
    automation_db.add(user_role)
    automation_db.flush()
    approval = automation_db.scalar(
        select(ApprovalTask).where(
            ApprovalTask.tenant_id == tenant_id,
            ApprovalTask.decision_id == decision.id,
        )
    )
    approval.status = "approved"
    approval.resolved_at = datetime.now(timezone.utc)
    approval.decision_actor_id = approver_id
    approval.due_date = datetime.now(timezone.utc) + timedelta(hours=72)
    automation_db.commit()
    request.status = "approved"
    automation_db.commit()

    automation_db.delete(user_role)
    automation_db.commit()
    with pytest.raises(ActionForbidden, match="no longer satisfies"):
        execute_mock_purchase_order(
            automation_db,
            tenant_id,
            request.id,
            user_id,
            decision_id=decision.id,
        )


def test_payload_change_before_reconciliation_keeps_action_failed(automation_db):
    tenant_id, user_id, request, decision = create_action_context(automation_db)

    class FailingAdapter:
        def create(self, tenant_id, request):
            raise RuntimeError("uncertain")

    action, _ = execute_mock_purchase_order(
        automation_db,
        tenant_id,
        request.id,
        user_id,
        decision_id=decision.id,
        adapter=FailingAdapter(),
    )
    request.payload = {**request.payload, "amount": 777}
    automation_db.commit()
    reconciled = reconcile_mock_purchase_order(
        automation_db,
        tenant_id,
        request.id,
        user_id,
    )
    assert reconciled.status == "failed"
    assert reconciled.result.get("reconciliation_error")
    assert automation_db.get(AutomationAction, action.id).status == "failed"


def test_adapter_failure_is_persisted_and_reconciled(automation_db):
    tenant_id, user_id, request, decision = create_action_context(automation_db)

    class FailingAdapter:
        def create(self, tenant_id, request):
            raise RuntimeError("adapter unavailable")

    action, created = execute_mock_purchase_order(
        automation_db,
        tenant_id,
        request.id,
        user_id,
        decision_id=decision.id,
        adapter=FailingAdapter(),
    )
    assert created is True
    assert action.status == "failed"
    assert "error" in action.result

    reconciled = reconcile_mock_purchase_order(
        automation_db,
        tenant_id,
        request.id,
        user_id,
    )
    assert reconciled.status == "completed"
    assert reconciled.result["live_external_action"] is False
    repeat = reconcile_mock_purchase_order(
        automation_db,
        tenant_id,
        request.id,
        user_id,
    )
    assert repeat.status == "completed"
    assert repeat.id == action.id


@pytest.fixture
def postgres_automation_db():
    value = os.environ.get("M3_TEST_DATABASE_URL")
    if not value:
        pytest.skip(
            "M3_TEST_DATABASE_URL must point to an isolated PostgreSQL test database"
        )
    parsed = urlparse(value)
    if (
        parsed.path.lstrip("/") != "m3_test"
        or not (parsed.hostname or "").startswith("m3-postgres-test-")
    ):
        pytest.fail(
            "Refusing PostgreSQL test target; it must use the dedicated m3_test "
            "database and isolated m3-postgres-test hostname"
        )
    database_url = value.replace("postgresql+psycopg://", "postgresql://", 1)
    engine = create_engine(database_url, pool_size=8, max_overflow=8)
    with engine.connect() as connection:
        current = connection.exec_driver_sql(
            "SELECT version_num FROM alembic_version"
        ).scalar_one()
    if current != "a73e91c5d042":
        engine.dispose()
        pytest.fail("Disposable PostgreSQL database must be at Module 9 head")
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    tenant_ids = []
    try:
        yield session_factory, tenant_ids
    finally:
        if tenant_ids:
            with engine.begin() as connection:
                metadata = MetaData()
                for table_name in (
                    "automation_actions",
                    "approval_tasks",
                    "decisions",
                    "workflow_events",
                    "agent_tasks",
                    "llm_analyses",
                    "ml_predictions",
                    "workflow_runs",
                    "request_events",
                    "audit_logs",
                    "business_requests",
                    "workflow_definitions",
                    "policies",
                    "users",
                ):
                    table = Table(table_name, metadata, autoload_with=connection)
                    connection.execute(
                        delete(table).where(table.c.tenant_id.in_(tenant_ids))
                    )
                connection.execute(delete(Tenant).where(Tenant.id.in_(tenant_ids)))
        engine.dispose()


def create_postgres_action_context(session_factory, cleanup_ids, label):
    tenant_id = uuid4()
    user_id = uuid4()
    with session_factory() as db:
        db.add(Tenant(id=tenant_id, name=f"{label} {tenant_id}", status="active"))
        db.add(
            User(
                id=user_id,
                tenant_id=tenant_id,
                email=f"{user_id}@example.test",
                password_hash="test-only",
                status="active",
            )
        )
        admin_role = db.scalar(select(Role).where(Role.name == "admin"))
        if admin_role is None:
            admin_role = Role(name="admin")
            db.add(admin_role)
            db.flush()
        db.add(
            UserRole(
                tenant_id=tenant_id,
                user_id=user_id,
                role_id=admin_role.id,
            )
        )
        db.flush()
        request = BusinessRequest(
            tenant_id=tenant_id,
            submitted_by=user_id,
            request_type="purchase_request",
            status="approved",
            payload={
                "title": "Laptop",
                "description": "Replacement laptop",
                "amount": 400,
                "currency": "USD",
            },
        )
        db.add(request)
        db.flush()
        run = WorkflowRun(
            tenant_id=tenant_id,
            request_id=request.id,
            workflow_type="purchase_request",
            status="ready_for_decision",
            created_by=user_id,
            idempotency_key=f"purchase-request:{request.id}",
            metadata_json={"workflow_version": "1.0"},
        )
        db.add(run)
        db.flush()
        model_id = uuid4()
        db.add(MLModel(
            id=model_id, tenant_id=tenant_id, task_type="purchase_risk",
            model_name="test", version="v1", status="active",
            artifact_key=f"{tenant_id}/{model_id.hex}.joblib",
        ))
        db.flush()
        db.add(MLModelDeployment(
            tenant_id=tenant_id, task_type="purchase_risk", model_id=model_id,
        ))
        db.add(MLPrediction(
            tenant_id=tenant_id, request_id=request.id, workflow_run_id=run.id,
            payload_hash=canonical_decision_payload(request.payload),
            model_id=model_id, prediction="low", confidence=0.95,
            features_summary={"amount": request.payload["amount"]},
            created_at=datetime.now(timezone.utc), created_at_verified=True,
            created_at_provenance="application_prediction",
        ))
        rules = {
            "auto_approve_limit": 5000.0,
            "human_review_above": 8000.0,
            "require_human_review_for_elevated_risk": True,
            "reject_policy_conflicts": True,
            "approval_due_hours": 72,
            "approval_roles": ["admin", "approver"],
        }
        policy = Policy(
            tenant_id=tenant_id,
            policy_type="purchase_request",
            version="v1",
            rules=rules,
            active=True,
        )
        db.add(policy)
        db.flush()
        payload_hash = __import__(
            "backend.app.decisions.payload",
            fromlist=["canonical_decision_payload"],
        ).canonical_decision_payload(request.payload)
        decision = Decision(
            tenant_id=tenant_id,
            request_id=request.id,
            workflow_run_id=run.id,
            outcome="approved",
            rule_version="v1",
            explanation="Authorized test purchase",
            policy_id=policy.id,
            policy_version=policy.version,
            policy_snapshot={"id": str(policy.id), "version": "v1", "rules": rules},
            evidence_snapshot={"workflow_id": str(run.id), "request_id": str(request.id)},
            authorization_status="authoritative",
            payload_hash=payload_hash,
        )
        db.add(decision)
        db.commit()
        request_id = request.id
        decision_id = decision.id
    cleanup_ids.append(tenant_id)
    return tenant_id, user_id, request_id, decision_id


def test_postgres_concurrent_mock_action_is_single(postgres_automation_db):
    session_factory, cleanup_ids = postgres_automation_db
    tenant_id, user_id, request_id, decision_id = (
        create_postgres_action_context(
            session_factory,
            cleanup_ids,
            "Concurrency",
        )
    )

    def execute():
        with session_factory() as db:
            action, created = execute_mock_purchase_order(
                db,
                tenant_id,
                request_id,
                user_id,
                decision_id=decision_id,
            )
            return str(action.id), created

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: execute(), range(2)))
    assert len({action_id for action_id, _ in results}) == 1
    assert sum(created for _, created in results) == 1
    with session_factory() as db:
        assert db.scalar(
            select(func.count()).select_from(AutomationAction).where(
                AutomationAction.tenant_id == tenant_id,
                AutomationAction.request_id == request_id,
                AutomationAction.action_type == ACTION_TYPE,
            )
        ) == 1
