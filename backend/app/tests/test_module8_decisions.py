from uuid import uuid4
import os
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import MetaData, Table, create_engine, delete, select, func
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.api.routes.decisions import router as decisions_router
from backend.app.db.base import Base
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_tenant_id, get_current_user
from backend.app.main import app
from backend.app.decisions.service import (
    DecisionConflict,
    DecisionForbidden,
    evaluate_purchase_decision,
    resolve_approval,
    upsert_purchase_policy,
)
from backend.app.models import (
    ApprovalTask,
    BusinessRequest,
    Decision,
    LLMAnalysis,
    MLPrediction,
    Policy,
    Role,
    Tenant,
    User,
    UserRole,
    WorkflowRun,
)


@pytest.fixture
def decision_db(monkeypatch):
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
        app.dependency_overrides.clear()
        db.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def create_decision_context(db, amount=1000, policy=True):
    tenant_id = uuid4()
    submitter_id = uuid4()
    approver_id = uuid4()
    db.add(Tenant(id=tenant_id, name=f"Tenant {tenant_id}", status="active"))
    db.add_all(
        [
            User(
                id=submitter_id,
                tenant_id=tenant_id,
                email=f"{submitter_id}@example.test",
                password_hash="test-only",
                status="active",
            ),
            User(
                id=approver_id,
                tenant_id=tenant_id,
                email=f"{approver_id}@example.test",
                password_hash="test-only",
                status="active",
            ),
        ]
    )
    db.flush()
    request = BusinessRequest(
        tenant_id=tenant_id,
        submitted_by=submitter_id,
        request_type="purchase_request",
        status="in_review",
        payload={
            "title": "Laptop",
            "description": "Replacement laptop",
            "amount": amount,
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
        workflow_definition_id=None,
        created_by=submitter_id,
        idempotency_key=f"purchase-request:{request.id}",
        metadata_json={"workflow_version": "1.0"},
    )
    db.add(run)
    db.flush()
    if policy:
        db.add(
            Policy(
                tenant_id=tenant_id,
                policy_type="purchase_request",
                version="v1",
                rules={
                    "auto_approve_limit": 5000,
                    "human_review_above": 8000,
                    "require_human_review_for_elevated_risk": True,
                    "reject_policy_conflicts": True,
                    "approval_due_hours": 72,
                    "approval_roles": ["admin", "approver"],
                },
                active=True,
            )
        )
    db.commit()
    return tenant_id, submitter_id, approver_id, request, run


def test_no_policy_fails_closed_with_approval(decision_db):
    tenant_id, submitter_id, _, request, run = create_decision_context(
        decision_db,
        policy=False,
    )
    decision = evaluate_purchase_decision(
        decision_db,
        tenant_id,
        request.id,
        actor_user_id=submitter_id,
        workflow_run_id=run.id,
    )
    assert decision.outcome == "held"
    approval = decision_db.scalar(
        select(ApprovalTask).where(
            ApprovalTask.tenant_id == tenant_id,
            ApprovalTask.decision_id == decision.id,
        )
    )
    assert approval is not None
    assert approval.status == "pending"
    assert decision_db.get(BusinessRequest, request.id).status == "in_review"


def test_policy_auto_approval_is_tenant_configured_and_idempotent(decision_db):
    tenant_id, submitter_id, _, request, run = create_decision_context(
        decision_db,
        amount=400,
    )
    from backend.app.models import MLModel

    model_id = uuid4()
    decision_db.add(
        MLModel(
            id=model_id,
            tenant_id=tenant_id,
            task_type="purchase_risk",
            model_name="test",
            version="v1",
            status="active",
            artifact_key=f"{tenant_id}/{model_id.hex}.joblib",
        )
    )
    decision_db.flush()
    decision_db.add(
        MLPrediction(
            tenant_id=tenant_id,
            request_id=request.id,
            workflow_run_id=run.id,
            model_id=model_id,
            prediction="low",
            confidence=0.95,
            features_summary={"amount": 400},
        )
    )
    decision_db.add(
        LLMAnalysis(
            tenant_id=tenant_id,
            request_id=request.id,
            workflow_run_id=run.id,
            provider_name="test",
            model_name="test",
            prompt_version="v1",
            result_json={
                "summary": "Aligned",
                "risk_level": "low",
                "policy_alignment": "aligned",
                "requires_human_review": False,
                "evidence": [],
            },
        )
    )
    decision_db.commit()
    first = evaluate_purchase_decision(
        decision_db,
        tenant_id,
        request.id,
        actor_user_id=submitter_id,
        workflow_run_id=run.id,
    )
    second = evaluate_purchase_decision(
        decision_db,
        tenant_id,
        request.id,
        actor_user_id=submitter_id,
        workflow_run_id=run.id,
    )
    assert first.id == second.id
    assert first.outcome == "approved"
    assert decision_db.scalar(
        select(Decision.id).where(
            Decision.tenant_id == tenant_id,
            Decision.workflow_run_id == run.id,
        )
    ) == first.id
    assert decision_db.get(BusinessRequest, request.id).status == "approved"


def test_elevated_prediction_routes_to_human_review(decision_db):
    tenant_id, submitter_id, _, request, run = create_decision_context(
        decision_db,
        amount=1000,
    )
    model_id = uuid4()
    from backend.app.models import MLModel

    decision_db.add(
        MLModel(
            id=model_id,
            tenant_id=tenant_id,
            task_type="purchase_risk",
            model_name="test",
            version="v1",
            status="active",
            artifact_key=f"{tenant_id}/{model_id.hex}.joblib",
        )
    )
    decision_db.flush()
    decision_db.add(
        MLPrediction(
            tenant_id=tenant_id,
            request_id=request.id,
            workflow_run_id=run.id,
            model_id=model_id,
            prediction="elevated",
            confidence=0.99,
            features_summary={"amount": 1000},
        )
    )
    decision_db.commit()
    decision = evaluate_purchase_decision(
        decision_db,
        tenant_id,
        request.id,
        actor_user_id=submitter_id,
        workflow_run_id=run.id,
    )
    assert decision.outcome == "requires_human_review"


def test_policy_conflict_rejection_is_not_overridden_by_human(decision_db):
    tenant_id, submitter_id, _, request, run = create_decision_context(
        decision_db,
        amount=1000,
    )
    from backend.app.models import MLModel

    model_id = uuid4()
    decision_db.add(
        MLModel(
            id=model_id,
            tenant_id=tenant_id,
            task_type="purchase_risk",
            model_name="test",
            version="v1",
            status="active",
            artifact_key=f"{tenant_id}/{model_id.hex}.joblib",
        )
    )
    decision_db.flush()
    decision_db.add(
        LLMAnalysis(
            tenant_id=tenant_id,
            request_id=request.id,
            workflow_run_id=run.id,
            provider_name="test",
            model_name="test",
            prompt_version="v1",
            result_json={
                "summary": "Conflict",
                "risk_level": "medium",
                "policy_alignment": "conflict",
                "requires_human_review": True,
                "evidence": [],
            },
        )
    )
    decision_db.commit()
    decision = evaluate_purchase_decision(
        decision_db,
        tenant_id,
        request.id,
        actor_user_id=submitter_id,
        workflow_run_id=run.id,
    )
    assert decision.outcome == "rejected"
    assert decision_db.get(BusinessRequest, request.id).status == "rejected"


def test_cross_tenant_decision_lookup_is_denied(decision_db):
    tenant_id, submitter_id, _, request, run = create_decision_context(
        decision_db,
    )
    decision = evaluate_purchase_decision(
        decision_db,
        tenant_id,
        request.id,
        actor_user_id=submitter_id,
        workflow_run_id=run.id,
    )
    other_tenant = uuid4()
    from backend.app.decisions.service import get_decision

    assert get_decision(decision_db, other_tenant, decision.id) is None


def test_approval_resolution_prevents_self_approval_and_duplicate_resolution(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
        decision_db,
        amount=9000,
    )
    decision = evaluate_purchase_decision(
        decision_db,
        tenant_id,
        request.id,
        actor_user_id=submitter_id,
        workflow_run_id=run.id,
    )
    approval = decision_db.scalar(
        select(ApprovalTask).where(
            ApprovalTask.tenant_id == tenant_id,
            ApprovalTask.decision_id == decision.id,
        )
    )
    with pytest.raises(DecisionForbidden, match="submitter"):
        resolve_approval(
            decision_db,
            tenant_id,
            approval.id,
            submitter_id,
            {"admin"},
            "approved",
            "self approval",
        )
    resolved = resolve_approval(
        decision_db,
        tenant_id,
        approval.id,
        approver_id,
        {"approver"},
        "approved",
        "approved by separate approver",
    )
    assert resolved.status == "approved"
    assert decision_db.get(BusinessRequest, request.id).status == "approved"
    with pytest.raises(DecisionConflict, match="already been resolved"):
        resolve_approval(
            decision_db,
            tenant_id,
            approval.id,
            approver_id,
            {"approver"},
            "rejected",
            "duplicate",
        )


@pytest.fixture
def postgres_decision_db():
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
    if current != "3e8b1c2d4f75":
        engine.dispose()
        pytest.fail("Disposable PostgreSQL database must be at Module 8 head")
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    tenant_ids = []
    try:
        yield session_factory, tenant_ids
    finally:
        if tenant_ids:
            with engine.begin() as connection:
                metadata = MetaData()
                for table_name in (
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


def create_postgres_decision_context(session_factory, cleanup_ids, label):
    tenant_id = uuid4()
    submitter_id = uuid4()
    approver_id = uuid4()
    with session_factory() as db:
        db.add(Tenant(id=tenant_id, name=f"{label} {tenant_id}", status="active"))
        db.add_all(
            [
                User(
                    id=submitter_id,
                    tenant_id=tenant_id,
                    email=f"{submitter_id}@example.test",
                    password_hash="test-only",
                    status="active",
                ),
                User(
                    id=approver_id,
                    tenant_id=tenant_id,
                    email=f"{approver_id}@example.test",
                    password_hash="test-only",
                    status="active",
                ),
            ]
        )
        db.flush()
        request = BusinessRequest(
            tenant_id=tenant_id,
            submitted_by=submitter_id,
            request_type="purchase_request",
            status="in_review",
            payload={
                "title": "Laptop",
                "description": "Replacement laptop",
                "amount": 1000,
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
            created_by=submitter_id,
            idempotency_key=f"purchase-request:{request.id}",
            metadata_json={"workflow_version": "1.0"},
        )
        db.add(run)
        db.flush()
        db.add(
            Policy(
                tenant_id=tenant_id,
                policy_type="purchase_request",
                version="v1",
                rules={
                    "auto_approve_limit": 500,
                    "human_review_above": 800,
                    "require_human_review_for_elevated_risk": True,
                    "reject_policy_conflicts": True,
                    "approval_due_hours": 72,
                    "approval_roles": ["admin", "approver"],
                },
                active=True,
            )
        )
        db.commit()
        request_id = request.id
        run_id = run.id
    cleanup_ids.append(tenant_id)
    return tenant_id, submitter_id, approver_id, request_id, run_id


def test_postgres_cross_tenant_decision_isolation(
    postgres_decision_db,
):
    session_factory, cleanup_ids = postgres_decision_db
    tenant_a, user_a, _, request_a, run_a = create_postgres_decision_context(
        session_factory,
        cleanup_ids,
        "A",
    )
    tenant_b, _, _, _, _ = create_postgres_decision_context(
        session_factory,
        cleanup_ids,
        "B",
    )
    with session_factory() as db:
        decision = evaluate_purchase_decision(
            db,
            tenant_a,
            request_a,
            actor_user_id=user_a,
            workflow_run_id=run_a,
        )
        from backend.app.decisions.service import get_decision

        assert get_decision(db, tenant_b, decision.id) is None


def test_postgres_concurrent_decision_creation_is_single(
    postgres_decision_db,
):
    session_factory, cleanup_ids = postgres_decision_db
    tenant_id, submitter_id, _, request_id, run_id = (
        create_postgres_decision_context(
            session_factory,
            cleanup_ids,
            "Concurrency",
        )
    )

    def evaluate():
        with session_factory() as db:
            decision = evaluate_purchase_decision(
                db,
                tenant_id,
                request_id,
                actor_user_id=submitter_id,
                workflow_run_id=run_id,
            )
            return str(decision.id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(lambda _: evaluate(), range(2)))
    assert len(set(ids)) == 1
    with session_factory() as db:
        assert db.scalar(
            select(func.count()).select_from(Decision).where(
                Decision.tenant_id == tenant_id,
                Decision.workflow_run_id == run_id,
            )
        ) == 1
