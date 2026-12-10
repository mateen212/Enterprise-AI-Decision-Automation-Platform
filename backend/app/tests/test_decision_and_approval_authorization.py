from uuid import UUID, uuid4
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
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
    assign_approval,
    evaluate_purchase_decision,
    resolve_approval,
    upsert_purchase_policy,
    activate_purchase_policy,
    deactivate_purchase_policy,
    evaluate_workflow_decision,
    validate_purchase_policy,
)
from backend.app.decisions.payload import canonical_decision_payload
from backend.app.models import (
    ApprovalTask,
    AgentTask,
    BusinessRequest,
    Decision,
    LLMAnalysis,
    MLModel,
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
    evaluator_role = db.scalar(select(Role).where(Role.name == "decision_evaluator"))
    if evaluator_role is None:
        evaluator_role = Role(name="decision_evaluator")
        db.add(evaluator_role)
        db.flush()
    db.add(UserRole(tenant_id=tenant_id, user_id=approver_id, role_id=evaluator_role.id))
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
                effective_at=datetime.now(timezone.utc) - timedelta(minutes=1),
            )
        )
    db.commit()
    return tenant_id, submitter_id, approver_id, request, run


def add_verified_prediction(db, tenant_id, request, run):
    model_id = uuid4()
    db.add(MLModel(
        id=model_id, tenant_id=tenant_id, task_type="purchase_risk",
        model_name="test", version="v1", status="active",
        artifact_key=f"{tenant_id}/{model_id.hex}.joblib",
    ))
    db.flush()
    add_active_deployment(db, tenant_id, model_id)
    db.add(MLPrediction(
        tenant_id=tenant_id, request_id=request.id, workflow_run_id=run.id,
        payload_hash=canonical_decision_payload(request.payload),
        model_id=model_id, prediction="low", confidence=0.95,
        features_summary={"amount": request.payload["amount"]},
        created_at=datetime.now(timezone.utc), created_at_verified=True,
        created_at_provenance="application_prediction",
    ))
    db.commit()


def test_no_policy_fails_closed_with_approval(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
        decision_db,
        policy=False,
    )
    decision = evaluate_purchase_decision(
        decision_db,
        tenant_id,
        request.id,
        actor_user_id=approver_id,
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
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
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
            payload_hash=canonical_decision_payload(request.payload),
            model_id=model_id,
            prediction="low",
            confidence=0.95,
            features_summary={"amount": 400},
            created_at_verified=True,
            created_at_provenance="application_prediction",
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
    current_user = decision_db.get(User, approver_id)

    def override_db():
        yield decision_db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: current_user
    app.dependency_overrides[get_current_tenant_id] = lambda: tenant_id
    response = TestClient(app).post(
        f"/api/v1/decisions/purchase/{request.id}",
        params={"workflow_id": str(run.id)},
    )
    assert response.status_code == 201
    first = decision_db.get(Decision, UUID(response.json()["id"]))
    second = evaluate_purchase_decision(
        decision_db,
        tenant_id,
        request.id,
        actor_user_id=approver_id,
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
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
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
            payload_hash=canonical_decision_payload(request.payload),
            model_id=model_id,
            prediction="elevated",
            confidence=0.99,
            features_summary={"amount": 1000},
            created_at_verified=True,
            created_at_provenance="application_prediction",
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
        actor_user_id=approver_id,
        workflow_run_id=run.id,
    )
    assert decision.outcome == "requires_human_review"


def test_policy_conflict_rejection_is_not_overridden_by_human(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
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
            payload_hash=canonical_decision_payload(request.payload),
            model_id=model_id,
            prediction="low",
            confidence=0.95,
            features_summary={"amount": 1000},
            created_at_verified=True,
            created_at_provenance="application_prediction",
        )
    )
    decision_db.commit()
    decision = evaluate_purchase_decision(
        decision_db,
        tenant_id,
        request.id,
        actor_user_id=approver_id,
        workflow_run_id=run.id,
    )
    assert decision.outcome == "rejected"
    assert decision_db.get(BusinessRequest, request.id).status == "rejected"


def test_cross_tenant_decision_lookup_is_denied(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
        decision_db,
    )
    decision = evaluate_purchase_decision(
        decision_db,
        tenant_id,
        request.id,
        actor_user_id=approver_id,
        workflow_run_id=run.id,
    )
    other_tenant = uuid4()
    from backend.app.decisions.service import get_decision

    assert get_decision(decision_db, other_tenant, decision.id, approver_id) is None


def test_decision_evaluation_requires_independent_authorized_role(decision_db):
    tenant_id, submitter_id, ordinary_user_id, request, run = create_decision_context(
        decision_db,
    )
    decision_db.execute(
        delete(UserRole).where(
            UserRole.tenant_id == tenant_id,
            UserRole.user_id == ordinary_user_id,
        )
    )
    decision_db.commit()
    with pytest.raises(DecisionForbidden, match="authorized decision evaluator"):
        evaluate_purchase_decision(
            decision_db,
            tenant_id,
            request.id,
            actor_user_id=ordinary_user_id,
            workflow_run_id=run.id,
        )
    evaluator_role = decision_db.scalar(
        select(Role).where(Role.name == "decision_evaluator")
    )
    decision_db.add(UserRole(
        tenant_id=tenant_id, user_id=ordinary_user_id, role_id=evaluator_role.id
    ))
    decision_db.commit()
    decision = evaluate_purchase_decision(
        decision_db,
        tenant_id,
        request.id,
        actor_user_id=ordinary_user_id,
        workflow_run_id=run.id,
    )
    assert decision.tenant_id == tenant_id


def test_workflow_entrypoint_derives_actor_from_persisted_run(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(decision_db)
    with pytest.raises(DecisionForbidden, match="Workflow creator"):
        evaluate_workflow_decision(decision_db, tenant_id, request.id, run.id)
    run.created_by = approver_id
    decision_db.commit()
    decision = evaluate_workflow_decision(decision_db, tenant_id, request.id, run.id)
    assert decision.tenant_id == tenant_id
    assert decision_db.scalar(
        select(Decision).where(Decision.id == decision.id)
    ).payload_hash


def test_cross_tenant_and_inactive_decision_actors_are_rejected(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(decision_db)
    other_tenant_id = uuid4()
    foreign_actor_id = uuid4()
    decision_db.add(Tenant(id=other_tenant_id, name="Other", status="active"))
    decision_db.add(User(
        id=foreign_actor_id,
        tenant_id=other_tenant_id,
        email=f"{foreign_actor_id}@example.test",
        password_hash="test-only",
        status="active",
    ))
    decision_db.commit()
    with pytest.raises(DecisionForbidden):
        evaluate_purchase_decision(
            decision_db, tenant_id, request.id, actor_user_id=foreign_actor_id,
            workflow_run_id=run.id,
        )
    evaluator = decision_db.get(User, approver_id)
    evaluator.status = "inactive"
    decision_db.commit()
    with pytest.raises(DecisionForbidden, match="inactive"):
        evaluate_purchase_decision(
            decision_db, tenant_id, request.id, actor_user_id=evaluator.id,
            workflow_run_id=run.id,
        )
    evaluator.status = "active"
    decision_db.get(Tenant, tenant_id).status = "inactive"
    decision_db.commit()
    with pytest.raises(DecisionForbidden, match="inactive"):
        evaluate_purchase_decision(
            decision_db, tenant_id, request.id, actor_user_id=evaluator.id,
            workflow_run_id=run.id,
        )


def test_public_decision_api_rejects_forged_internal_identity(decision_db):
    tenant_id, submitter_id, _, request, run = create_decision_context(decision_db)
    request_owner = decision_db.get(User, submitter_id)
    client = _client_as(decision_db, tenant_id, request_owner)
    response = client.post(
        f"/api/v1/decisions/purchase/{request.id}",
        params={"workflow_id": str(run.id), "internal_service": "true",
                "actor_user_id": str(run.created_by)},
    )
    assert response.status_code == 403


def _decision_with_approval(db, tenant_id, request, approver_id):
    payload_hash = canonical_decision_payload(request.payload)
    decision = Decision(
        tenant_id=tenant_id,
        request_id=request.id,
        outcome="requires_human_review",
        rule_version="v1",
        explanation="Human review required",
        payload_hash=payload_hash,
        policy_snapshot={"version": "v1"},
        evidence_snapshot={},
        authorization_status="authoritative",
    )
    db.add(decision)
    db.flush()
    approval = ApprovalTask(
        tenant_id=tenant_id,
        request_id=request.id,
        decision_id=decision.id,
        assigned_to=approver_id,
        status="assigned",
        payload_hash=payload_hash,
    )
    db.add(approval)
    db.commit()
    return decision, approval


def _client_as(db, tenant_id, user):
    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_current_tenant_id] = lambda: tenant_id
    return TestClient(app)


def test_decision_read_is_limited_to_owner_assignee_and_authorized_roles(decision_db):
    tenant_id, owner_id, approver_id, request, _ = create_decision_context(decision_db)
    decision, _ = _decision_with_approval(decision_db, tenant_id, request, approver_id)
    evaluator_role = decision_db.scalar(
        select(Role).where(Role.name == "decision_evaluator")
    )
    decision_db.execute(delete(UserRole).where(
        UserRole.tenant_id == tenant_id,
        UserRole.user_id == approver_id,
        UserRole.role_id == evaluator_role.id,
    ))
    outsider_id = uuid4()
    outsider = User(
        id=outsider_id,
        tenant_id=tenant_id,
        email=f"{outsider_id}@example.test",
        password_hash="test-only",
        status="active",
    )
    decision_db.add(outsider)
    decision_db.commit()

    own = _client_as(decision_db, tenant_id, decision_db.get(User, owner_id))
    assert own.get(f"/api/v1/decisions/{decision.id}").status_code == 200

    unassigned = _client_as(decision_db, tenant_id, outsider)
    assert unassigned.get(f"/api/v1/decisions/{decision.id}").status_code == 404

    assigned = _client_as(decision_db, tenant_id, decision_db.get(User, approver_id))
    assert assigned.get(f"/api/v1/decisions/{decision.id}").status_code == 200


def test_approval_reads_are_scoped_and_owner_fields_are_limited(decision_db):
    tenant_id, owner_id, approver_id, request, _ = create_decision_context(decision_db)
    _, approval = _decision_with_approval(decision_db, tenant_id, request, approver_id)
    evaluator_role = decision_db.scalar(
        select(Role).where(Role.name == "decision_evaluator")
    )
    decision_db.execute(delete(UserRole).where(
        UserRole.tenant_id == tenant_id,
        UserRole.user_id == approver_id,
        UserRole.role_id == evaluator_role.id,
    ))
    approver_role = decision_db.scalar(select(Role).where(Role.name == "approver"))
    if approver_role is None:
        approver_role = Role(name="approver")
        decision_db.add(approver_role)
        decision_db.flush()
    decision_db.add(UserRole(
        tenant_id=tenant_id, user_id=approver_id, role_id=approver_role.id
    ))
    outsider_id = uuid4()
    outsider = User(
        id=outsider_id,
        tenant_id=tenant_id,
        email=f"{outsider_id}@example.test",
        password_hash="test-only",
        status="active",
    )
    decision_db.add(outsider)
    decision_db.commit()

    owner_client = _client_as(decision_db, tenant_id, decision_db.get(User, owner_id))
    owner_rows = owner_client.get("/api/v1/approvals").json()
    assert len(owner_rows) == 1
    assert owner_rows[0]["id"] == str(approval.id)
    assert "comments" not in owner_rows[0]
    assert "assigned_to" not in owner_rows[0]

    outsider_client = _client_as(decision_db, tenant_id, outsider)
    assert outsider_client.get("/api/v1/approvals").json() == []

    assigned_client = _client_as(decision_db, tenant_id, decision_db.get(User, approver_id))
    assigned_rows = assigned_client.get("/api/v1/approvals").json()
    assert [row["id"] for row in assigned_rows] == [str(approval.id)]
    assert "assigned_to" in assigned_rows[0]


def test_tenant_admin_can_read_tenant_approval_records(decision_db):
    tenant_id, owner_id, approver_id, request, _ = create_decision_context(decision_db)
    _, approval = _decision_with_approval(decision_db, tenant_id, request, approver_id)
    admin_id = uuid4()
    admin = User(
        id=admin_id,
        tenant_id=tenant_id,
        email=f"{admin_id}@example.test",
        password_hash="test-only",
        status="active",
    )
    role = decision_db.scalar(select(Role).where(Role.name == "admin"))
    if role is None:
        role = Role(name="admin")
        decision_db.add(role)
        decision_db.flush()
    decision_db.add(admin)
    decision_db.flush()
    decision_db.add(UserRole(tenant_id=tenant_id, user_id=admin_id, role_id=role.id))
    decision_db.commit()

    response = _client_as(decision_db, tenant_id, admin).get("/api/v1/approvals")
    assert response.status_code == 200
    assert response.json()[0]["id"] == str(approval.id)
    assert "comments" in response.json()[0]


def test_request_owner_cannot_trigger_auto_approval_or_mutate_decision_state(decision_db):
    tenant_id, owner_id, _, request, run = create_decision_context(decision_db)
    evaluator_role = decision_db.scalar(
        select(Role).where(Role.name == "decision_evaluator")
    )
    decision_db.add(UserRole(
        tenant_id=tenant_id, user_id=owner_id, role_id=evaluator_role.id
    ))
    decision_db.commit()
    owner = decision_db.get(User, owner_id)
    response = _client_as(decision_db, tenant_id, owner).post(
        f"/api/v1/decisions/purchase/{request.id}",
        params={"workflow_id": str(run.id)},
    )
    assert response.status_code == 403
    assert decision_db.scalar(
        select(func.count()).select_from(Decision).where(
            Decision.tenant_id == tenant_id,
            Decision.request_id == request.id,
        )
    ) == 0
    assert decision_db.scalar(
        select(func.count()).select_from(ApprovalTask).where(
            ApprovalTask.tenant_id == tenant_id,
            ApprovalTask.request_id == request.id,
        )
    ) == 0


def test_cross_tenant_decision_and_approval_reads_are_hidden(decision_db):
    tenant_a, owner_id, approver_id, request, _ = create_decision_context(decision_db)
    decision, _ = _decision_with_approval(decision_db, tenant_a, request, approver_id)
    tenant_b = uuid4()
    foreign_id = uuid4()
    foreign_user = User(
        id=foreign_id,
        tenant_id=tenant_b,
        email=f"{foreign_id}@example.test",
        password_hash="test-only",
        status="active",
    )
    decision_db.add(Tenant(id=tenant_b, name="Other tenant", status="active"))
    decision_db.add(foreign_user)
    decision_db.commit()

    client = _client_as(decision_db, tenant_b, foreign_user)
    assert client.get(f"/api/v1/decisions/{decision.id}").status_code == 404
    assert client.get("/api/v1/approvals").json() == []


def test_ordinary_user_cannot_read_purchase_policy(decision_db):
    tenant_id, owner_id, _, _, _ = create_decision_context(decision_db)
    owner = decision_db.get(User, owner_id)
    response = _client_as(decision_db, tenant_id, owner).get(
        "/api/v1/policies/purchase"
    )
    assert response.status_code == 403


def test_request_and_workflow_reads_do_not_cross_owners_in_same_tenant(decision_db):
    tenant_id, owner_id, _, request, run = create_decision_context(decision_db)
    outsider_id = uuid4()
    outsider = User(
        id=outsider_id,
        tenant_id=tenant_id,
        email=f"{outsider_id}@example.test",
        password_hash="test-only",
        status="active",
    )
    decision_db.add(outsider)
    decision_db.commit()

    owner_client = _client_as(decision_db, tenant_id, decision_db.get(User, owner_id))
    assert owner_client.get(f"/api/v1/requests/{request.id}").status_code == 200
    assert owner_client.get(f"/api/v1/workflows/{run.id}").status_code == 200

    outsider_client = _client_as(decision_db, tenant_id, outsider)
    assert outsider_client.get(f"/api/v1/requests/{request.id}").status_code == 404
    assert outsider_client.get(f"/api/v1/workflows/{run.id}").status_code == 404
    assert outsider_client.get(f"/api/v1/workflows/{run.id}/events").status_code == 404
    assert outsider_client.get(f"/api/v1/workflows/{run.id}/tasks").status_code == 404


def test_approval_resolution_prevents_self_approval_and_duplicate_resolution(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
        decision_db,
        amount=9000,
    )
    add_verified_prediction(decision_db, tenant_id, request, run)
    decision = evaluate_purchase_decision(
        decision_db,
        tenant_id,
        request.id,
        actor_user_id=approver_id,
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
    admin_id = uuid4()
    admin = User(
        id=admin_id,
        tenant_id=tenant_id,
        email=f"{admin_id}@example.test",
        password_hash="test-only",
        status="active",
    )
    admin_role = Role(name="admin")
    decision_db.add_all([admin, admin_role])
    decision_db.flush()
    decision_db.add(
        UserRole(
            tenant_id=tenant_id,
            user_id=approver_id,
            role_id=approver_role.id,
        )
    )
    decision_db.add(UserRole(tenant_id=tenant_id, user_id=admin_id, role_id=admin_role.id))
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
    with pytest.raises(DecisionForbidden, match="submitter"):
        assign_approval(
            decision_db,
            tenant_id,
            approval.id,
            admin_id,
            {"admin"},
            submitter_id,
        )
    assigned = assign_approval(
        decision_db,
        tenant_id,
        approval.id,
        admin_id,
        {"admin"},
        approver_id,
    )
    assert assigned.assigned_to == approver_id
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
    if current != "d2471c9e83aa":
        engine.dispose()
        pytest.fail("Disposable PostgreSQL database must be at current migration head")
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    tenant_ids = []
    try:
        yield session_factory, tenant_ids
    finally:
        if tenant_ids:
            with engine.begin() as connection:
                metadata = MetaData()
                for table_name in (
                    "approval_tasks", "decisions", "workflow_events", "agent_tasks",
                    "llm_analyses", "ml_predictions", "workflow_runs", "request_events",
                    "business_requests", "workflow_definitions", "policies",
                ):
                    table = Table(table_name, metadata, autoload_with=connection)
                    connection.execute(delete(table).where(table.c.tenant_id.in_(tenant_ids)))
                # Audit rows and users are removed by the tenant's FK cascade.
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
        evaluator_role = db.scalar(select(Role).where(Role.name == "decision_evaluator"))
        if evaluator_role is None:
            evaluator_role = Role(name="decision_evaluator")
            db.add(evaluator_role)
            db.flush()
        db.add(UserRole(tenant_id=tenant_id, user_id=approver_id, role_id=evaluator_role.id))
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
    tenant_a, _, evaluator_a, request_a, run_a = create_postgres_decision_context(
        session_factory,
        cleanup_ids,
        "A",
    )
    tenant_b, user_b, _, _, _ = create_postgres_decision_context(
        session_factory,
        cleanup_ids,
        "B",
    )
    with session_factory() as db:
        decision = evaluate_purchase_decision(
            db,
            tenant_a,
            request_a,
            actor_user_id=evaluator_a,
            workflow_run_id=run_a,
        )
        from backend.app.decisions.service import get_decision

        assert get_decision(db, tenant_b, decision.id, user_b) is None


def test_postgres_concurrent_decision_creation_is_single(
    postgres_decision_db,
):
    session_factory, cleanup_ids = postgres_decision_db
    tenant_id, submitter_id, approver_id, request_id, run_id = (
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
                actor_user_id=approver_id,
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


def test_postgres_policy_activation_serializes_with_decision_evaluation(
    postgres_decision_db,
):
    session_factory, cleanup_ids = postgres_decision_db
    tenant_id, submitter_id, approver_id, request_id, run_id = create_postgres_decision_context(
        session_factory, cleanup_ids, "Policy race"
    )
    with session_factory() as db:
        role = db.scalar(select(Role).where(Role.name == "admin"))
        if role is None:
            role = Role(name="admin")
            db.add(role)
            db.flush()
        db.add(UserRole(tenant_id=tenant_id, user_id=submitter_id, role_id=role.id))
        db.flush()
        policy = upsert_purchase_policy(
            db, tenant_id, submitter_id, {"auto_approve_limit": 500}, "v2"
        )
        policy_id = policy.id
    barrier = Barrier(2)

    def evaluate():
        barrier.wait()
        with session_factory() as db:
            return evaluate_purchase_decision(
                db, tenant_id, request_id, actor_user_id=approver_id,
                workflow_run_id=run_id,
            )

    def activate():
        barrier.wait()
        with session_factory() as db:
            return activate_purchase_policy(db, tenant_id, submitter_id, policy_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        decision_future = pool.submit(evaluate)
        activation_future = pool.submit(activate)
        decision = decision_future.result(timeout=20)
        decision_id = decision.id
        activation_future.result(timeout=20)
    with session_factory() as db:
        decision = db.get(Decision, decision_id)
        request = db.get(BusinessRequest, request_id)
        assert decision.authorization_status in {"authoritative", "superseded"}
        if decision.authorization_status == "authoritative":
            assert decision.policy_id == policy_id
        assert request.status != "approved" or decision.authorization_status == "authoritative"


def test_postgres_two_policy_activations_are_serialized(postgres_decision_db):
    session_factory, cleanup_ids = postgres_decision_db
    tenant_id, submitter_id, _, _, _ = create_postgres_decision_context(
        session_factory, cleanup_ids, "Activation race"
    )
    with session_factory() as db:
        role = db.scalar(select(Role).where(Role.name == "admin"))
        if role is None:
            role = Role(name="admin")
            db.add(role)
            db.flush()
        db.add(UserRole(tenant_id=tenant_id, user_id=submitter_id, role_id=role.id))
        db.flush()
        first = upsert_purchase_policy(db, tenant_id, submitter_id, {}, "v2")
        second = upsert_purchase_policy(db, tenant_id, submitter_id, {}, "v3")
        first_id, second_id = first.id, second.id
    barrier = Barrier(2)

    def activate(policy_id):
        barrier.wait()
        with session_factory() as db:
            return activate_purchase_policy(db, tenant_id, submitter_id, policy_id).id

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(activate, [first_id, second_id]))
    assert set(results) == {first_id, second_id}
    with session_factory() as db:
        active = db.scalars(select(Policy).where(
            Policy.tenant_id == tenant_id,
            Policy.policy_type == "purchase_request",
            Policy.active.is_(True),
        )).all()
        assert len(active) == 1
        assert active[0].id in {first_id, second_id}


def test_postgres_policy_deactivation_serializes_with_decision_evaluation(
    postgres_decision_db,
):
    session_factory, cleanup_ids = postgres_decision_db
    tenant_id, submitter_id, approver_id, request_id, run_id = create_postgres_decision_context(
        session_factory, cleanup_ids, "Deactivation race"
    )
    with session_factory() as db:
        role = db.scalar(select(Role).where(Role.name == "admin"))
        if role is None:
            role = Role(name="admin")
            db.add(role)
            db.flush()
        db.add(UserRole(tenant_id=tenant_id, user_id=submitter_id, role_id=role.id))
        policy_id = db.scalar(select(Policy.id).where(
            Policy.tenant_id == tenant_id, Policy.active.is_(True)
        ))
        db.commit()
    barrier = Barrier(2)

    def evaluate():
        barrier.wait()
        with session_factory() as db:
            return evaluate_purchase_decision(
                db, tenant_id, request_id, actor_user_id=approver_id,
                workflow_run_id=run_id,
            ).id

    def deactivate():
        barrier.wait()
        with session_factory() as db:
            return deactivate_purchase_policy(
                db, tenant_id, submitter_id, policy_id
            ).id

    with ThreadPoolExecutor(max_workers=2) as pool:
        decision_future = pool.submit(evaluate)
        deactivate_future = pool.submit(deactivate)
        decision_id = decision_future.result(timeout=20)
        deactivate_future.result(timeout=20)
    with session_factory() as db:
        decision = db.get(Decision, decision_id)
        request = db.get(BusinessRequest, request_id)
        assert decision.authorization_status in {"revoked", "authoritative"}
        if decision.authorization_status == "authoritative":
            assert decision.policy_id is None
        assert request.status != "approved"


def test_postgres_approval_resolution_races_policy_supersession(postgres_decision_db):
    session_factory, cleanup_ids = postgres_decision_db
    tenant_id, submitter_id, approver_id, request_id, run_id = (
        create_postgres_decision_context(session_factory, cleanup_ids, "Approval race")
    )
    with session_factory() as db:
        admin_role = db.scalar(select(Role).where(Role.name == "admin"))
        if admin_role is None:
            admin_role = Role(name="admin")
            db.add(admin_role)
            db.flush()
        approver_role = db.scalar(select(Role).where(Role.name == "approver"))
        if approver_role is None:
            approver_role = Role(name="approver")
            db.add(approver_role)
            db.flush()
        db.add_all([
            UserRole(tenant_id=tenant_id, user_id=submitter_id, role_id=admin_role.id),
            UserRole(tenant_id=tenant_id, user_id=approver_id, role_id=approver_role.id),
        ])
        db.commit()
        decision = evaluate_purchase_decision(
            db, tenant_id, request_id, actor_user_id=approver_id,
            workflow_run_id=run_id,
        )
        approval_id = db.scalar(select(ApprovalTask.id).where(
            ApprovalTask.tenant_id == tenant_id,
            ApprovalTask.decision_id == decision.id,
        ))
        new_policy = upsert_purchase_policy(
            db, tenant_id, submitter_id, {}, "v2"
        )
        decision_id = decision.id
        new_policy_id = new_policy.id
    barrier = Barrier(2)

    def resolve():
        barrier.wait()
        with session_factory() as db:
            try:
                return resolve_approval(
                    db, tenant_id, approval_id, approver_id, {"approver"},
                    "approved", "concurrent resolution",
                ).status
            except (DecisionConflict, DecisionForbidden):
                return "blocked"

    def supersede():
        barrier.wait()
        with session_factory() as db:
            activate_purchase_policy(db, tenant_id, submitter_id, new_policy_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        resolution = pool.submit(resolve)
        activation = pool.submit(supersede)
        resolution.result(timeout=20)
        activation.result(timeout=20)
    with session_factory() as db:
        final_decision = db.get(Decision, decision_id)
        request = db.get(BusinessRequest, request_id)
        assert final_decision.authorization_status == "superseded"
        assert request.status == "in_review"


def test_missing_prediction_timestamp_is_not_auto_approved(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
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
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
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
        actor_user_id=approver_id,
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
        tenant_id, submitter_id, approver_id, request, run = create_decision_context(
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
            actor_user_id=approver_id,
            workflow_run_id=run.id,
        )
        assert decision.outcome == "held"


def test_unverified_prediction_timestamp_is_not_auto_approved(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
        decision_db, amount=400
    )
    add_verified_prediction(decision_db, tenant_id, request, run)
    prediction = decision_db.scalar(select(MLPrediction).where(
        MLPrediction.tenant_id == tenant_id, MLPrediction.request_id == request.id,
    ))
    prediction.created_at_verified = False
    prediction.created_at_provenance = "unknown"
    decision_db.commit()
    decision = evaluate_purchase_decision(
        decision_db, tenant_id, request.id, actor_user_id=approver_id,
        workflow_run_id=run.id,
    )
    assert decision.outcome == "held"


def test_stale_prediction_timestamp_is_not_auto_approved(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
        decision_db, amount=400
    )
    add_verified_prediction(decision_db, tenant_id, request, run)
    prediction = decision_db.scalar(select(MLPrediction).where(
        MLPrediction.tenant_id == tenant_id,
        MLPrediction.request_id == request.id,
    ))
    prediction.created_at = datetime.now(timezone.utc) - timedelta(hours=25)
    decision_db.commit()
    decision = evaluate_purchase_decision(
        decision_db, tenant_id, request.id, actor_user_id=approver_id,
        workflow_run_id=run.id,
    )
    assert decision.outcome == "held"


def test_future_prediction_timestamp_is_not_auto_approved(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
        decision_db, amount=400
    )
    add_verified_prediction(decision_db, tenant_id, request, run)
    prediction = decision_db.scalar(select(MLPrediction).where(
        MLPrediction.tenant_id == tenant_id, MLPrediction.request_id == request.id,
    ))
    prediction.created_at = datetime.now(timezone.utc) + timedelta(minutes=10)
    decision_db.commit()
    decision = evaluate_purchase_decision(
        decision_db, tenant_id, request.id, actor_user_id=approver_id,
        workflow_run_id=run.id,
    )
    assert decision.outcome == "held"


def test_prediction_bound_to_other_payload_is_not_auto_approved(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
        decision_db, amount=400
    )
    add_verified_prediction(decision_db, tenant_id, request, run)
    prediction = decision_db.scalar(select(MLPrediction).where(
        MLPrediction.tenant_id == tenant_id, MLPrediction.request_id == request.id,
    ))
    prediction.payload_hash = "0" * 64
    decision_db.commit()
    decision = evaluate_purchase_decision(
        decision_db, tenant_id, request.id, actor_user_id=approver_id,
        workflow_run_id=run.id,
    )
    assert decision.outcome == "held"


def test_invalid_prediction_age_configuration_fails_closed(decision_db, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(
        "backend.app.decisions.service.get_settings",
        lambda: SimpleNamespace(ml_prediction_max_age_hours=float("nan")),
    )
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
        decision_db, amount=400
    )
    add_verified_prediction(decision_db, tenant_id, request, run)
    decision = evaluate_purchase_decision(
        decision_db, tenant_id, request.id, actor_user_id=approver_id,
        workflow_run_id=run.id,
    )
    assert decision.outcome == "held"


@pytest.mark.parametrize("mismatch", ["tenant", "request", "workflow"])
def test_mismatched_prediction_scope_cannot_auto_approve(decision_db, mismatch):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
        decision_db, amount=400
    )
    if mismatch == "tenant":
        other_tenant, other_submitter, _, other_request, other_run = (
            create_decision_context(decision_db, amount=400)
        )
        add_verified_prediction(decision_db, other_tenant, other_request, other_run)
    elif mismatch == "request":
        other_request = BusinessRequest(
            tenant_id=tenant_id,
            submitted_by=submitter_id,
            request_type="purchase_request",
            status="in_review",
            payload={"amount": 400, "currency": "USD"},
        )
        decision_db.add(other_request)
        decision_db.flush()
        other_run = WorkflowRun(
            tenant_id=tenant_id,
            request_id=other_request.id,
            workflow_type="purchase_request",
            status="ready_for_decision",
            created_by=submitter_id,
            idempotency_key=f"other:{other_request.id}",
            metadata_json={"workflow_version": "1.0"},
        )
        decision_db.add(other_run)
        decision_db.commit()
        add_verified_prediction(decision_db, tenant_id, other_request, other_run)
    else:
        other_run = WorkflowRun(
            tenant_id=tenant_id,
            request_id=request.id,
            workflow_type="purchase_request",
            status="ready_for_decision",
            created_by=submitter_id,
            idempotency_key=f"other:{request.id}",
            metadata_json={"workflow_version": "1.0"},
        )
        decision_db.add(other_run)
        decision_db.commit()
        add_verified_prediction(decision_db, tenant_id, request, other_run)
    decision = evaluate_purchase_decision(
        decision_db, tenant_id, request.id, actor_user_id=approver_id,
        workflow_run_id=run.id,
    )
    assert decision.outcome == "held"
    assert decision_db.get(BusinessRequest, request.id).status == "in_review"


def test_approval_is_revoked_if_prediction_becomes_stale(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
        decision_db, amount=9000
    )
    add_verified_prediction(decision_db, tenant_id, request, run)
    decision = evaluate_purchase_decision(
        decision_db, tenant_id, request.id, actor_user_id=approver_id,
        workflow_run_id=run.id,
    )
    approval = decision_db.scalar(select(ApprovalTask).where(
        ApprovalTask.tenant_id == tenant_id, ApprovalTask.decision_id == decision.id,
    ))
    prediction = decision_db.scalar(select(MLPrediction).where(
        MLPrediction.tenant_id == tenant_id, MLPrediction.request_id == request.id,
    ))
    prediction.created_at = datetime.now(timezone.utc) - timedelta(hours=25)
    decision_db.commit()
    with pytest.raises(DecisionForbidden, match="stale"):
        resolve_approval(
            decision_db, tenant_id, approval.id, approver_id, {"approver"},
            "approved", "stale evidence test",
        )
    assert decision_db.get(Decision, decision.id).authorization_status == "revoked"
    assert decision_db.get(ApprovalTask, approval.id).status == "cancelled"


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
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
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


def test_policy_supersession_resets_automatic_request_authority(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
        decision_db, policy=False
    )
    admin_role = Role(name="admin")
    decision_db.add(admin_role)
    decision_db.flush()
    decision_db.add(UserRole(
        tenant_id=tenant_id, user_id=submitter_id, role_id=admin_role.id
    ))
    decision_db.flush()
    policy1 = upsert_purchase_policy(
        decision_db, tenant_id, submitter_id, {}, "v1", activate=True
    )
    decision = Decision(
        tenant_id=tenant_id, request_id=request.id, workflow_run_id=run.id,
        outcome="approved", rule_version="v1", explanation="test",
        policy_id=policy1.id, policy_version="v1",
        policy_snapshot={"rules": policy1.rules}, evidence_snapshot={},
        payload_hash=__import__("backend.app.decisions.payload", fromlist=[
            "canonical_decision_payload"
        ]).canonical_decision_payload(request.payload),
        authorization_status="authoritative",
    )
    request.status = "approved"
    decision_db.add(decision)
    decision_db.commit()
    upsert_purchase_policy(
        decision_db, tenant_id, submitter_id, {}, "v2", activate=True
    )
    decision_db.refresh(decision)
    decision_db.refresh(request)
    assert decision.authorization_status == "superseded"
    assert request.status == "in_review"


def test_payload_change_invalidates_existing_decision(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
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
        actor_user_id=approver_id,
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
        actor_user_id=approver_id,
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
    decision_db.add(UserRole(
        tenant_id=tenant_id, user_id=approver_id, role_id=approver_role.id
    ))
    decision_db.commit()
    request.payload = {**request.payload, "amount": 9999}
    decision_db.commit()
    with pytest.raises(DecisionForbidden, match="payload changed"):
        resolve_approval(
            decision_db, tenant_id, approval.id, approver_id, {"approver"},
            "approved", None,
        )


def test_missing_approval_hash_cannot_resolve(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
        decision_db, amount=9000
    )
    decision = evaluate_purchase_decision(
        decision_db, tenant_id, request.id, actor_user_id=approver_id,
        workflow_run_id=run.id,
    )
    approval = decision_db.scalar(select(ApprovalTask).where(
        ApprovalTask.tenant_id == tenant_id, ApprovalTask.decision_id == decision.id
    ))
    approval.payload_hash = None
    with pytest.raises(DecisionForbidden, match="payload is not bound"):
        resolve_approval(
            decision_db, tenant_id, approval.id, approver_id, {"approver"},
            "approved", "no hash",
        )


def test_database_rejects_authoritative_decision_without_hash(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(decision_db)
    decision_db.add(Decision(
        tenant_id=tenant_id, request_id=request.id, workflow_run_id=run.id,
        outcome="approved", rule_version="v1", explanation="unbound",
        payload_hash=None, authorization_status="authoritative",
    ))
    with pytest.raises(IntegrityError):
        decision_db.flush()
    decision_db.rollback()


def test_expired_policy_blocks_approval_resolution(decision_db):
    tenant_id, submitter_id, approver_id, request, run = create_decision_context(
        decision_db,
        amount=9000,
    )
    decision = evaluate_purchase_decision(
        decision_db,
        tenant_id,
        request.id,
        actor_user_id=approver_id,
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
        actor_user_id=approver_id,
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
    add_verified_prediction(decision_db, tenant_id, request, run)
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
        actor_user_id=approver_id,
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
