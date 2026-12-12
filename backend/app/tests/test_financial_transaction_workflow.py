from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from backend.app.db.base import Base
from backend.app.identity.service import get_or_create_role
from backend.app.identity.dependencies import get_current_tenant_id, get_current_user
from backend.app.db.session import get_db
from backend.app.main import app
from backend.app.models import (
    AuditLog,
    AutomationAction,
    BusinessRequest,
    Policy,
    RequestEvent,
    Tenant,
    User,
    UserRole,
)
from backend.app.requests.financial_transactions import (
    FinancialPolicyError,
    FinancialWorkflowError,
    FinancialWorkflowForbidden,
    activate_financial_policy,
    execute_mock_financial_transaction,
    process_financial_transaction,
    review_financial_transaction,
    upsert_financial_policy,
)


DEFAULT_POLICY = {
    "maximum_amount": 10000,
    "restricted_currencies": [],
    "required_reviewer_roles": ["approver"],
    "risk_rules": [
        {"id": "high_value", "when": {"amount_min": 5000}, "risk_level": "high",
         "explanation": "High value transaction requires careful review."}
    ],
}


@pytest.fixture
def finance_db():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    with Session(engine) as db:
        tenant = Tenant(id=uuid4(), name="Synthetic Finance", slug=f"finance-{uuid4()}", status="active")
        other_tenant = Tenant(id=uuid4(), name="Other Finance", slug=f"other-finance-{uuid4()}", status="active")
        owner = User(id=uuid4(), tenant_id=tenant.id, email="owner@example.test", password_hash="test", status="active")
        evaluator = User(id=uuid4(), tenant_id=tenant.id, email="evaluator@example.test", password_hash="test", status="active")
        approver = User(id=uuid4(), tenant_id=tenant.id, email="approver@example.test", password_hash="test", status="active")
        admin = User(id=uuid4(), tenant_id=tenant.id, email="admin@example.test", password_hash="test", status="active")
        outsider = User(id=uuid4(), tenant_id=other_tenant.id, email="outsider@example.test", password_hash="test", status="active")
        db.add_all([tenant, other_tenant, owner, evaluator, approver, admin, outsider])
        db.flush()
        for user, role_name in ((evaluator, "decision_evaluator"), (approver, "approver"), (admin, "admin")):
            role = get_or_create_role(db, role_name)
            db.add(UserRole(tenant_id=tenant.id, user_id=user.id, role_id=role.id))
        policy = upsert_financial_policy(db, tenant.id, admin.id, DEFAULT_POLICY, "v1")
        activate_financial_policy(db, tenant.id, admin.id, policy.id)
        request = BusinessRequest(
            id=uuid4(), tenant_id=tenant.id, submitted_by=owner.id,
            request_type="financial_transaction", status="submitted",
            payload={
                "title": "Synthetic supplier transfer",
                "description": "Synthetic transaction for workflow tests",
                "amount": 7000,
                "currency": "USD",
                "category_details": {
                    "transaction_reference": "SYNTH-001",
                    "counterparty": "Synthetic Supplier",
                },
            },
        )
        db.add(request)
        db.commit()
        yield db, tenant, other_tenant, owner, evaluator, approver, admin, outsider, request
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def test_financial_transaction_requires_review_and_mock_action_is_idempotent(finance_db):
    db, tenant, _, owner, evaluator, approver, _, _, request = finance_db
    evaluated = process_financial_transaction(db, tenant.id, evaluator.id, request.id)
    assert evaluated["status"] == "in_review"
    assert evaluated["risk_level"] == "high"
    assert evaluated["policy_evaluation"]["matched_rule_id"] == "high_value"
    with pytest.raises(FinancialWorkflowForbidden, match="non-owner"):
        review_financial_transaction(db, tenant.id, owner.id, request.id, "approve", "Owner cannot approve")
    with pytest.raises(FinancialWorkflowError, match="approved transaction"):
        execute_mock_financial_transaction(db, tenant.id, approver.id, request.id)
    reviewed = review_financial_transaction(db, tenant.id, approver.id, request.id, "approve", "Synthetic independent approval")
    assert reviewed["status"] == "approved"
    executed = execute_mock_financial_transaction(db, tenant.id, approver.id, request.id)
    replay = execute_mock_financial_transaction(db, tenant.id, approver.id, request.id)
    assert executed["status"] == "completed"
    assert executed["result"]["execution_mode"] == "mock"
    assert "No external payment" in executed["result"]["message"]
    assert replay["idempotent_replay"] is True
    assert db.scalar(select(AutomationAction).where(
        AutomationAction.tenant_id == tenant.id,
        AutomationAction.request_id == request.id,
        AutomationAction.action_type == "mock_financial_transaction",
    )) is not None
    events = db.scalars(select(RequestEvent).where(RequestEvent.request_id == request.id)).all()
    assert {event.event_type for event in events} >= {
        "financial_transaction_evaluated", "financial_transaction_reviewed",
        "financial_transaction_mock_executed",
    }
    assert db.scalar(select(AuditLog).where(
        AuditLog.request_id == request.id,
        AuditLog.event_type == "financial_transaction_mock_executed",
    )) is not None


def test_financial_policy_limit_rejects_without_execution(finance_db):
    db, tenant, _, _, evaluator, approver, _, _, request = finance_db
    request.payload = {**request.payload, "amount": 10001}
    db.commit()
    result = process_financial_transaction(db, tenant.id, evaluator.id, request.id)
    assert result["status"] == "rejected"
    assert result["policy_evaluation"]["matched_rule_id"] == "maximum_amount"
    with pytest.raises(FinancialWorkflowError, match="approved transaction"):
        execute_mock_financial_transaction(db, tenant.id, approver.id, request.id)


def test_financial_policy_is_tenant_scoped_and_required(finance_db):
    db, _, other_tenant, _, evaluator, _, _, outsider, request = finance_db
    with pytest.raises(LookupError, match="not found"):
        process_financial_transaction(db, other_tenant.id, outsider.id, request.id)
    db.query(Policy).filter(Policy.tenant_id == request.tenant_id).update({Policy.active: False})
    db.commit()
    with pytest.raises(FinancialPolicyError, match="No effective active"):
        process_financial_transaction(db, request.tenant_id, evaluator.id, request.id)


def test_financial_policy_versions_are_immutable_and_validate_roles(finance_db):
    db, tenant, _, _, _, _, admin, _, _ = finance_db
    changed = {**DEFAULT_POLICY, "maximum_amount": 20000}
    with pytest.raises(FinancialPolicyError, match="immutable"):
        upsert_financial_policy(db, tenant.id, admin.id, changed, "v1")
    invalid = {**DEFAULT_POLICY, "required_reviewer_roles": ["decision_evaluator"]}
    with pytest.raises(FinancialPolicyError, match="admin and/or approver"):
        upsert_financial_policy(db, tenant.id, admin.id, invalid, "v2")


def test_financial_review_rejects_stale_policy_evaluation(finance_db):
    db, tenant, _, _, evaluator, approver, admin, _, request = finance_db
    process_financial_transaction(db, tenant.id, evaluator.id, request.id)
    version_two = upsert_financial_policy(
        db, tenant.id, admin.id,
        {**DEFAULT_POLICY, "maximum_amount": 9000}, "v2",
    )
    activate_financial_policy(db, tenant.id, admin.id, version_two.id)
    with pytest.raises(FinancialWorkflowError, match="policy changed"):
        review_financial_transaction(db, tenant.id, approver.id, request.id, "approve", "Stale approval attempt")


def test_financial_transaction_api_intake_policy_review_and_mock_execution(finance_db):
    db, tenant, _, owner, evaluator, approver, _, _, _ = finance_db
    current = {"actor": owner}

    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: current["actor"]
    app.dependency_overrides[get_current_tenant_id] = lambda: tenant.id
    try:
        client = TestClient(app)
        body = {
            "request_type": "financial_transaction",
            "payload": {
                "title": "Synthetic payment request",
                "description": "Synthetic API lifecycle test",
                "amount": 7000,
                "currency": "USD",
                "category_details": {
                    "transaction_reference": "API-SYNTH-001",
                    "counterparty": "Synthetic Counterparty",
                },
            },
        }
        created = client.post("/api/v1/requests", json=body)
        assert created.status_code == 201
        assert created.json()["workflow_support"] == "manual_financial_review"
        request_id = created.json()["id"]
        duplicate = client.post("/api/v1/requests", json=body)
        assert duplicate.status_code == 409

        current["actor"] = evaluator
        evaluated = client.post(f"/api/v1/financial-transactions/{request_id}/process", json={})
        assert evaluated.status_code == 200
        assert evaluated.json()["risk_level"] == "high"
        current["actor"] = owner
        owner_review = client.post(f"/api/v1/financial-transactions/{request_id}/review", json={
            "outcome": "approve", "comment": "Owner must not approve",
        })
        assert owner_review.status_code == 403
        current["actor"] = approver
        reviewed = client.post(f"/api/v1/financial-transactions/{request_id}/review", json={
            "outcome": "approve", "comment": "Independent synthetic approval",
        })
        assert reviewed.status_code == 200 and reviewed.json()["status"] == "approved"
        executed = client.post(f"/api/v1/financial-transactions/{request_id}/execute-mock")
        assert executed.status_code == 200
        assert executed.json()["result"]["execution_mode"] == "mock"
        replay = client.post(f"/api/v1/financial-transactions/{request_id}/execute-mock")
        assert replay.status_code == 200 and replay.json()["idempotent_replay"] is True
    finally:
        app.dependency_overrides.clear()
