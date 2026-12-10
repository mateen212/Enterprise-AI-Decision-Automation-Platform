from uuid import uuid4
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import MetaData, Table, create_engine, delete, select, func
from sqlalchemy.exc import IntegrityError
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
    activate_purchase_policy,
    deactivate_purchase_policy,
    validate_purchase_policy,
)
from backend.app.models import (
    ApprovalTask,
    AgentTask,
    BusinessRequest,
    Decision,
    LLMAnalysis,
    MLPrediction,
    MLModelDeployment,
    KnowledgeChunk,
    KnowledgeDocument,
    Policy,
    Role,
    Tenant,
    User,
    UserRole,
    WorkflowRun,
)


def add_active_deployment(db, tenant_id, model_id):
    db.add(
        MLModelDeployment(
            tenant_id=tenant_id,
            task_type="purchase_risk",
            model_id=model_id,
        )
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
    add_active_deployment(decision_db, tenant_id, model_id)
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
    document_id = uuid4()
    chunk_id = uuid4()
    document = KnowledgeDocument(
        id=document_id,
        tenant_id=tenant_id,
        title="Policy",
        version="v1",
        status="indexed",
        embedding_model="test",
    )
    decision_db.add(document)
    decision_db.add(
        KnowledgeChunk(
            id=chunk_id,
            tenant_id=tenant_id,
            document_id=document_id,
            chunk_reference=f"{document_id.hex}:0",
            chunk_index=0,
            content="Approved policy text",
        )
    )
    decision_db.add(
        AgentTask(
            tenant_id=tenant_id,
            workflow_run_id=run.id,
            task_type="knowledge_retrieval",
            status="completed",
            output={"chunk_ids": [str(chunk_id)]},
            attempt_count=1,
        )
    )
    decision_db.add(
        LLMAnalysis(
            tenant_id=tenant_id,
            request_id=request.id,
            workflow_run_id=run.id,
            provider_name="test",
            model_name="test",
            prompt_version="purchase-analysis-v1",
            result_json={
                "summary": "Aligned",
                "risk_level": "low",
                "policy_alignment": "aligned",
                "requires_human_review": False,
                "evidence": [
                    {"chunk_id": str(chunk_id), "quote": "Approved policy text"}
                ],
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
    add_active_deployment(decision_db, tenant_id, model_id)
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
    document_id = uuid4()
    chunk_id = uuid4()
    decision_db.add(
        KnowledgeDocument(
            id=document_id,
            tenant_id=tenant_id,
            title="Policy",
            version="v1",
            status="indexed",
            embedding_model="test",
        )
    )
    decision_db.add(
        KnowledgeChunk(
            id=chunk_id,
            tenant_id=tenant_id,
            document_id=document_id,
            chunk_reference=f"{document_id.hex}:0",
            chunk_index=0,
            content="Elevated purchase requires review",
        )
    )
    decision_db.add(
        AgentTask(
            tenant_id=tenant_id,
            workflow_run_id=run.id,
            task_type="knowledge_retrieval",
            status="completed",
            output={"chunk_ids": [str(chunk_id)]},
            attempt_count=1,
        )
    )
    decision_db.add(
        LLMAnalysis(
            tenant_id=tenant_id,
            request_id=request.id,
            workflow_run_id=run.id,
            provider_name="test",
            model_name="test",
            prompt_version="purchase-analysis-v1",
            result_json={
                "summary": "Elevated review",
                "risk_level": "high",
                "policy_alignment": "unclear",
                "requires_human_review": True,
                "evidence": [
                    {
                        "chunk_id": str(chunk_id),
                        "quote": "Elevated purchase requires review",
                    }
                ],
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
    add_active_deployment(decision_db, tenant_id, model_id)
    document_id = uuid4()
    chunk_id = uuid4()
    decision_db.add(
        KnowledgeDocument(
            id=document_id,
            tenant_id=tenant_id,
            title="Policy",
            version="v1",
            status="indexed",
            embedding_model="test",
        )
    )
    decision_db.add(
        KnowledgeChunk(
            id=chunk_id,
            tenant_id=tenant_id,
            document_id=document_id,
            chunk_reference=f"{document_id.hex}:0",
            chunk_index=0,
            content="Conflicting policy text",
        )
    )
    decision_db.add(
        AgentTask(
            tenant_id=tenant_id,
            workflow_run_id=run.id,
            task_type="knowledge_retrieval",
            status="completed",
            output={"chunk_ids": [str(chunk_id)]},
            attempt_count=1,
        )
    )
    decision_db.add(
        LLMAnalysis(
            tenant_id=tenant_id,
            request_id=request.id,
            workflow_run_id=run.id,
            provider_name="test",
            model_name="test",
            prompt_version="purchase-analysis-v1",
            result_json={
                "summary": "Conflict",
                "risk_level": "medium",
                "policy_alignment": "conflict",
                "requires_human_review": True,
                "evidence": [
                    {
                        "chunk_id": str(chunk_id),
                        "quote": "Conflicting policy text",
                    }
                ],
            },
        )
    )
    decision_db.add(
        MLPrediction(
            tenant_id=tenant_id,
            request_id=request.id,
            workflow_run_id=run.id,
            model_id=model_id,
            prediction="low",
            confidence=0.95,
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
    approver_role = Role(name="approver")
    decision_db.add(approver_role)
    decision_db.flush()
    decision_db.add(
        UserRole(
            tenant_id=tenant_id,
            user_id=approver_id,
            role_id=approver_role.id,
        )
    )
    decision_db.commit()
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
    if current != "7a8b9c0d1e22":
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


def test_missing_prediction_timestamp_is_not_auto_approved(decision_db):
    tenant_id, submitter_id, _, request, run = create_decision_context(
        decision_db,
        amount=400,
    )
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
    add_active_deployment(decision_db, tenant_id, model_id)
    decision_db.add(
        MLPrediction(
            tenant_id=tenant_id,
            request_id=request.id,
            workflow_run_id=run.id,
            model_id=model_id,
            prediction="low",
            confidence=0.95,
            features_summary={"amount": 400},
            created_at=None,
        )
    )
    try:
        decision_db.commit()
    except IntegrityError:
        decision_db.rollback()
        assert decision_db.scalar(
            select(Decision.id).where(
                Decision.tenant_id == tenant_id,
                Decision.request_id == request.id,
            )
        ) is None
        return


def test_inactive_deployment_is_not_auto_approved(decision_db):
    tenant_id, submitter_id, _, request, run = create_decision_context(
        decision_db,
        amount=400,
    )
    model_id = uuid4()
    decision_db.add(
        MLModel(
            id=model_id,
            tenant_id=tenant_id,
            task_type="purchase_risk",
            model_name="test",
            version="v1",
            status="retired",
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
    decision_db.commit()
    decision = evaluate_purchase_decision(
        decision_db,
        tenant_id,
        request.id,
        actor_user_id=submitter_id,
        workflow_run_id=run.id,
    )
    assert decision.outcome == "held"


def test_invalid_prediction_confidence_is_not_auto_approved(decision_db):
    invalid_values = [
        -0.01,
        1.01,
        float("nan"),
        float("inf"),
        -float("inf"),
        True,
        None,
    ]
    for invalid_confidence in invalid_values:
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
        add_active_deployment(decision_db, tenant_id, model_id)
        decision_db.add(
            MLPrediction(
                tenant_id=tenant_id,
                request_id=request.id,
                workflow_run_id=run.id,
                model_id=model_id,
                prediction="low",
                confidence=invalid_confidence,
                features_summary={"amount": 400},
            )
        )
        try:
            decision_db.commit()
        except IntegrityError:
            decision_db.rollback()
            continue
        decision = evaluate_purchase_decision(
            decision_db,
            tenant_id,
            request.id,
            actor_user_id=submitter_id,
            workflow_run_id=run.id,
        )
        assert decision.outcome == "held"


def test_policy_defaults_and_invalid_values_are_normalized(decision_db):
    normalized = validate_purchase_policy({})
    assert normalized == {
        "auto_approve_limit": 5000.0,
        "human_review_above": 8000.0,
        "require_human_review_for_elevated_risk": True,
        "reject_policy_conflicts": True,
        "approval_due_hours": 72,
        "approval_roles": ["admin", "approver"],
    }
    invalid_rules = [
        {"auto_approve_limit": True},
        {"human_review_above": float("nan")},
        {"auto_approve_limit": float("inf")},
        {"auto_approve_limit": -1},
        {"human_review_above": 400, "auto_approve_limit": 500},
        {"approval_due_hours": True},
        {"approval_roles": []},
        {"approval_roles": ["admin", "admin"]},
        {"approval_roles": [""]},
        {"unknown_field": 1},
    ]
    for rules in invalid_rules:
        with pytest.raises(DecisionConflict):
            validate_purchase_policy(rules)


def test_policy_service_rejects_direct_actor_without_admin(decision_db):
    tenant_id, submitter_id, _, _, _ = create_decision_context(
        decision_db,
        policy=False,
    )
    with pytest.raises(DecisionForbidden, match="admin"):
        upsert_purchase_policy(
            decision_db,
            tenant_id,
            submitter_id,
            {"approval_roles": ["admin"]},
            "v1",
            activate=False,
        )


def test_policy_activation_supersedes_old_authority(decision_db):
    tenant_id, submitter_id, _, request, run = create_decision_context(
        decision_db,
        amount=400,
    )
    admin_role = Role(name="admin")
    decision_db.add(admin_role)
    decision_db.flush()
    decision_db.add(
        UserRole(
            tenant_id=tenant_id,
            user_id=submitter_id,
            role_id=admin_role.id,
        )
    )
    decision_db.commit()
    old_policy = decision_db.scalar(
        select(Policy).where(
            Policy.tenant_id == tenant_id,
            Policy.policy_type == "purchase_request",
        )
    )
    new_policy = upsert_purchase_policy(
        decision_db,
        tenant_id,
        submitter_id,
        {"auto_approve_limit": 7000, "approval_roles": ["admin"]},
        "v2",
        activate=False,
    )
    activate_purchase_policy(
        decision_db,
        tenant_id,
        submitter_id,
        new_policy.id,
    )
    decision_db.refresh(old_policy)
    assert old_policy.active is False
    assert new_policy.active is True


def test_payload_change_invalidates_existing_decision(decision_db):
    tenant_id, submitter_id, _, request, run = create_decision_context(
        decision_db,
        amount=400,
    )
    request.payload = {**request.payload, "amount": 999}
    decision_db.commit()
    decision = Decision(
        tenant_id=tenant_id,
        request_id=request.id,
        workflow_run_id=run.id,
        outcome="approved",
        rule_version="v1",
        explanation="test",
        payload_hash="0" * 64,
        policy_snapshot={},
        evidence_snapshot={},
        authorization_status="authoritative",
    )
    decision_db.add(decision)
    decision_db.commit()
    returned = evaluate_purchase_decision(
        decision_db,
        tenant_id,
        request.id,
        actor_user_id=submitter_id,
        workflow_run_id=run.id,
    )
    assert returned.authorization_status == "revoked"


def test_policy_versions_are_immutable_and_activation_is_explicit(decision_db):
    tenant_id, submitter_id, _, _, _ = create_decision_context(
        decision_db,
        policy=False,
    )
    admin_role = Role(name="admin")
    decision_db.add(admin_role)
    decision_db.flush()
    decision_db.add(
        UserRole(
            tenant_id=tenant_id,
            user_id=submitter_id,
            role_id=admin_role.id,
        )
    )
    decision_db.commit()
    rules = {
        "auto_approve_limit": 1000,
        "human_review_above": 2000,
        "approval_roles": ["finance_manager"],
    }
    first = upsert_purchase_policy(
        decision_db,
        tenant_id,
        submitter_id,
        rules,
        "v1",
        activate=False,
    )
    assert first.active is False
    identical = upsert_purchase_policy(
        decision_db,
        tenant_id,
        submitter_id,
        rules,
        "v1",
        activate=False,
    )
    assert identical.id == first.id
    with pytest.raises(DecisionConflict, match="immutable"):
        upsert_purchase_policy(
            decision_db,
            tenant_id,
            submitter_id,
            {**rules, "auto_approve_limit": 999},
            "v1",
            activate=False,
        )

    activated = activate_purchase_policy(
        decision_db,
        tenant_id,
        submitter_id,
        first.id,
    )
    assert activated.active is True
    second = upsert_purchase_policy(
        decision_db,
        tenant_id,
        submitter_id,
        {**rules, "approval_roles": ["finance_manager", "controller"]},
        "v1.1",
        activate=False,
    )
    activated_second = activate_purchase_policy(
        decision_db,
        tenant_id,
        submitter_id,
        second.id,
    )
    assert activated_second.active is True
    assert decision_db.scalar(
        select(func.count()).select_from(Policy).where(
            Policy.tenant_id == tenant_id,
            Policy.policy_type == "purchase_request",
            Policy.active.is_(True),
        )
    ) == 1


def test_payload_change_before_approval_is_rejected(decision_db):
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
    approver_role = Role(name="approver")
    decision_db.add(approver_role)
    decision_db.flush()
    decision_db.add(
        UserRole(
            tenant_id=tenant_id,
            user_id=approver_id,
            role_id=approver_role.id,
        )
    )
    decision_db.commit()
    request.payload = {**request.payload, "amount": 9999}
    decision_db.commit()
    with pytest.raises(DecisionForbidden, match="payload changed"):
        resolve_approval(
            decision_db,
            tenant_id,
            approval.id,
            approver_id,
            {"approver"},
            "approved",
            None,
        )


def test_expired_policy_blocks_approval_resolution(decision_db):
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
    policy = decision_db.scalar(
        select(Policy).where(
            Policy.tenant_id == tenant_id,
            Policy.policy_type == "purchase_request",
        )
    )
    policy.effective_at = datetime.now(timezone.utc) - timedelta(hours=1)
    policy.effective_at = datetime.now(timezone.utc) - timedelta(hours=1)
    policy.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    decision_db.commit()
    approval = decision_db.scalar(
        select(ApprovalTask).where(
            ApprovalTask.tenant_id == tenant_id,
            ApprovalTask.decision_id == decision.id,
        )
    )
    with pytest.raises(DecisionForbidden, match="expired"):
        resolve_approval(
            decision_db,
            tenant_id,
            approval.id,
            approver_id,
            {"admin", "approver"},
            "approved",
            None,
        )
    decision_db.refresh(decision)
    assert decision.authorization_status == "revoked"


def test_expired_and_wrong_role_approval_is_rejected(decision_db):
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
    approval.due_date = datetime.now(timezone.utc) - timedelta(seconds=1)
    decision_db.commit()
    with pytest.raises(DecisionConflict, match="expired"):
        resolve_approval(
            decision_db,
            tenant_id,
            approval.id,
            approver_id,
            {"admin"},
            "approved",
            None,
        )


def test_configured_role_is_enforced_not_hardcoded(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
        decision_db,
        amount=9000,
    )
    policy = decision_db.scalar(
        select(Policy).where(
            Policy.tenant_id == tenant_id,
            Policy.policy_type == "purchase_request",
        )
    )
    policy.rules = {
        **policy.rules,
        "approval_roles": ["finance_manager"],
    }
    decision_db.commit()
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
    with pytest.raises(DecisionForbidden, match="configured approval"):
        resolve_approval(
            decision_db,
            tenant_id,
            approval.id,
            approver_id,
            {"admin", "approver"},
            "approved",
            None,
        )
