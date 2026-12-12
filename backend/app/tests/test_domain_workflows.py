from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.app.audit.service import record_security_denial
from backend.app.db.base import Base
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_tenant_id, get_current_user
from backend.app.identity.service import get_or_create_role
from backend.app.main import app
from backend.app.models import AuditLog, AutomationAction, BusinessRequest, Policy, RequestEvent, Tenant, User, UserRole
from backend.app.requests.domain_workflows import (
    DomainPolicyError, DomainWorkflowError, DomainWorkflowForbidden,
    activate_domain_policy, execute_domain_mock, process_domain_request,
    provide_invoice_information, review_domain_request, upsert_domain_policy,
)

POLICIES = {
    "employee_request": {"required_reviewer_roles": ["approver"], "maximum_leave_days": 10,
        "restricted_resources": ["production-root"]},
    "vendor_invoice": {"required_reviewer_roles": ["approver"], "maximum_amount": 20000,
        "purchase_order_required": True},
    "operational_issue": {"required_reviewer_roles": ["approver"],
        "escalate_severities": ["high", "critical"], "reject_severities": []},
}


@pytest.fixture
def domain_db():
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    with Session(engine) as db:
        tenant = Tenant(id=uuid4(), name="Synthetic Domain A", slug=f"domain-{uuid4()}", status="active")
        other = Tenant(id=uuid4(), name="Synthetic Domain B", slug=f"other-{uuid4()}", status="active")
        owner = User(id=uuid4(), tenant_id=tenant.id, email="employee@test.invalid", password_hash="test", status="active")
        evaluator = User(id=uuid4(), tenant_id=tenant.id, email="evaluator@test.invalid", password_hash="test", status="active")
        approver = User(id=uuid4(), tenant_id=tenant.id, email="approver@test.invalid", password_hash="test", status="active")
        admin = User(id=uuid4(), tenant_id=tenant.id, email="admin@test.invalid", password_hash="test", status="active")
        outsider = User(id=uuid4(), tenant_id=other.id, email="outsider@test.invalid", password_hash="test", status="active")
        db.add_all([tenant, other, owner, evaluator, approver, admin, outsider]); db.flush()
        for user, role in ((evaluator, "decision_evaluator"), (approver, "approver"), (admin, "admin")):
            db.add(UserRole(tenant_id=tenant.id, user_id=user.id, role_id=get_or_create_role(db, role).id))
        requests = {}
        payloads = {
            "employee_request": {"title": "Synthetic leave", "description": "Synthetic leave request", "category_details": {"request_kind": "leave", "start_date": "2026-12-20", "end_date": "2026-12-22"}},
            "vendor_invoice": {"title": "Synthetic invoice", "description": "Synthetic invoice", "amount": 1200, "currency": "USD", "category_details": {"vendor_id": "vendor-A", "invoice_number": "INV-A", "invoice_date": "2026-12-01", "purchase_order": "PO-A"}},
            "operational_issue": {"title": "Synthetic service alert", "description": "Synthetic issue", "category_details": {"affected_service": "api", "severity": "high"}},
        }
        for request_type, payload in payloads.items():
            policy = upsert_domain_policy(db, tenant.id, admin.id, request_type, "v1", POLICIES[request_type])
            activate_domain_policy(db, tenant.id, admin.id, request_type, policy.id)
            request = BusinessRequest(id=uuid4(), tenant_id=tenant.id, submitted_by=owner.id,
                request_type=request_type, status="submitted", payload=payload)
            if request_type == "vendor_invoice":
                request.import_identity_key = "a" * 64
            db.add(request); requests[request_type] = request
        db.commit()
        yield db, tenant, other, owner, evaluator, approver, admin, outsider, requests
    Base.metadata.drop_all(bind=engine); engine.dispose()


def test_all_three_workflows_process_review_mock_and_idempotency(domain_db):
    db, tenant, _, owner, evaluator, approver, _, _, requests = domain_db
    for kind, request in requests.items():
        processed = process_domain_request(db, tenant.id, evaluator.id, request.id)
        assert processed["status"] == "in_review"
        if kind == "employee_request": assert processed["classification"] == "leave" and processed["leave_days"] == 3
        if kind == "vendor_invoice": assert processed["invoice_match_status"] == "reference_present"
        if kind == "operational_issue": assert processed["outcome"] == "escalate" and processed["severity"] == "high"
        with pytest.raises(DomainWorkflowForbidden):
            review_domain_request(db, tenant.id, owner.id, request.id, "approve", "Owner cannot approve")
        approved = review_domain_request(db, tenant.id, approver.id, request.id, "approve", "Synthetic independent approval")
        assert approved["status"] == "approved"
        first = execute_domain_mock(db, tenant.id, approver.id, request.id)
        replay = execute_domain_mock(db, tenant.id, approver.id, request.id)
        assert first["status"] == "completed" and replay["idempotent_replay"] is True
        assert first["result"]["mock"] is True
        assert "No external system" in first["result"]["message"]
        assert db.scalar(select(AutomationAction).where(AutomationAction.request_id == request.id))
        events = db.scalars(select(RequestEvent).where(RequestEvent.request_id == request.id)).all()
        assert any(e.event_type.endswith("_processed") for e in events)
        assert any(e.event_type.endswith("_reviewed") for e in events)
        assert any(e.event_type.endswith("_mock_executed") for e in events)
        assert db.scalar(select(AuditLog).where(AuditLog.request_id == request.id))


def test_policy_blocks_restricted_access_missing_po_and_disallowed_severity(domain_db):
    db, tenant, _, _, evaluator, approver, admin, _, requests = domain_db
    access = requests["employee_request"]
    access.payload = {**access.payload, "category_details": {"request_kind": "system_access", "requested_resource": "production-root"}}
    invoice = requests["vendor_invoice"]
    invoice.payload = {**invoice.payload, "category_details": {"vendor_id": "vendor-A", "invoice_number": "INV-A", "invoice_date": "2026-12-01"}}
    ops = requests["operational_issue"]
    ops.payload = {**ops.payload, "category_details": {"affected_service": "api", "severity": "critical"}}
    policy = upsert_domain_policy(db, tenant.id, admin.id, "operational_issue", "v2", {
        **POLICIES["operational_issue"], "reject_severities": ["critical"], "escalate_severities": ["high"]})
    activate_domain_policy(db, tenant.id, admin.id, "operational_issue", policy.id)
    db.commit()
    assert process_domain_request(db, tenant.id, evaluator.id, access.id)["outcome"] == "reject"
    assert process_domain_request(db, tenant.id, evaluator.id, invoice.id)["outcome"] == "request_information"
    rejected = process_domain_request(db, tenant.id, evaluator.id, ops.id)
    assert rejected["outcome"] == "reject" and rejected["status"] == "rejected"
    with pytest.raises(DomainWorkflowError): execute_domain_mock(db, tenant.id, approver.id, ops.id)


def test_employee_leave_above_tenant_limit_is_rejected(domain_db):
    db, tenant, _, _, evaluator, approver, _, _, requests = domain_db
    leave = requests["employee_request"]
    leave.payload = {**leave.payload, "category_details": {
        "request_kind": "leave", "start_date": "2026-12-20", "end_date": "2027-01-02"}}
    db.commit()
    result = process_domain_request(db, tenant.id, evaluator.id, leave.id)
    assert result["leave_days"] > 10
    assert result["outcome"] == "reject" and result["status"] == "rejected"
    with pytest.raises(DomainWorkflowError): execute_domain_mock(db, tenant.id, approver.id, leave.id)


def test_invoice_information_request_resumes_with_new_decision(domain_db):
    db, tenant, _, owner, evaluator, approver, _, _, requests = domain_db
    invoice = requests["vendor_invoice"]
    invoice.payload = {**invoice.payload, "category_details": {
        "vendor_id": "vendor-A", "invoice_number": "INV-A", "invoice_date": "2026-12-01"}}
    db.commit()
    first = process_domain_request(db, tenant.id, evaluator.id, invoice.id)
    assert first["outcome"] == "request_information"
    requested = review_domain_request(db, tenant.id, approver.id, invoice.id,
        "request_information", "Please provide the purchase-order reference")
    assert requested["status"] == "in_review"
    with pytest.raises(DomainWorkflowForbidden):
        provide_invoice_information(db, tenant.id, approver.id, invoice.id, "PO-UPDATED")
    supplied = provide_invoice_information(db, tenant.id, owner.id, invoice.id, "PO-UPDATED")
    assert supplied["status"] == "submitted"
    second = process_domain_request(db, tenant.id, evaluator.id, invoice.id)
    assert second["outcome"] == "require_human_review"
    assert second["invoice_match_status"] == "reference_present"
    assert review_domain_request(db, tenant.id, approver.id, invoice.id,
        "approve", "Invoice verified")["status"] == "approved"
    assert execute_domain_mock(db, tenant.id, approver.id, invoice.id)["status"] == "completed"


def test_cross_tenant_and_policy_authorization_fail_closed(domain_db):
    db, tenant, other, owner, evaluator, approver, admin, outsider, requests = domain_db
    request = requests["employee_request"]
    with pytest.raises(LookupError): process_domain_request(db, other.id, outsider.id, request.id)
    with pytest.raises(DomainWorkflowForbidden): upsert_domain_policy(db, tenant.id, owner.id,
        "employee_request", "v2", POLICIES["employee_request"])
    db.query(Policy).filter(Policy.tenant_id == tenant.id, Policy.policy_type == "vendor_invoice").update({Policy.active: False})
    db.commit()
    with pytest.raises(DomainPolicyError, match="No effective active"):
        process_domain_request(db, tenant.id, evaluator.id, requests["vendor_invoice"].id)


def test_import_shaped_request_fails_safely_without_category_details(domain_db):
    db, tenant, _, _, evaluator, _, _, _, _ = domain_db
    imported = BusinessRequest(id=uuid4(), tenant_id=tenant.id, submitted_by=evaluator.id,
        request_type="operational_issue", status="submitted",
        payload={"title": "CSV imported", "description": "Synthetic row"})
    db.add(imported); db.commit()
    with pytest.raises(DomainWorkflowError, match="category_details"):
        process_domain_request(db, tenant.id, evaluator.id, imported.id)


def test_domain_api_lifecycle_and_cross_tenant_denial(domain_db):
    db, tenant, other, owner, evaluator, approver, _, outsider, requests = domain_db
    current = {"actor": evaluator, "tenant": tenant.id}
    def override_db(): yield db
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: current["actor"]
    app.dependency_overrides[get_current_tenant_id] = lambda: current["tenant"]
    try:
        client = TestClient(app)
        invalid_bodies = [
            {"request_type": "employee_request", "payload": {"title": "bad employee", "description": "test", "category_details": {"request_kind": "system_access", "requested_resource": {"bad": "type"}}}},
            {"request_type": "vendor_invoice", "payload": {"title": "bad invoice", "description": "test", "amount": 10, "currency": "USD", "category_details": {"vendor_id": "v", "invoice_number": "i", "invoice_date": "2026-12-01", "purchase_order": ""}}},
            {"request_type": "operational_issue", "payload": {"title": "bad issue", "description": "test", "category_details": {"affected_service": "api", "severity": []}}},
        ]
        assert all(client.post("/api/v1/requests", json=body).status_code == 422 for body in invalid_bodies)
        issue = requests["operational_issue"]
        issue_route = f"/api/v1/domain-workflows/operational_issue/{issue.id}"
        assert client.post(issue_route + "/process").json()["outcome"] == "escalate"
        list_result = client.get("/api/v1/dashboard/requests").json()
        assert next(item for item in list_result["items"] if item["id"] == str(issue.id))["escalation_status"] == "escalated"
        request = requests["employee_request"]
        route = f"/api/v1/domain-workflows/employee_request/{request.id}"
        assert client.post(route + "/process").status_code == 200
        current.update(actor=owner)
        assert client.post(route + "/review", json={"outcome": "approve", "comment": "self"}).status_code == 403
        current.update(actor=approver)
        assert client.post(route + "/review", json={"outcome": "approve", "comment": "approved"}).status_code == 200
        assert client.post(route + "/execute-mock").status_code == 200
        current.update(actor=outsider, tenant=other.id)
        assert client.get("/api/v1/policies/domain/employee_request").status_code == 403
        assert client.put("/api/v1/policies/domain/employee_request", json={
            "version": "v2", "rules": POLICIES["employee_request"]}).status_code == 403
        db.add(UserRole(tenant_id=other.id, user_id=outsider.id,
            role_id=get_or_create_role(db, "admin").id)); db.commit()
        policy_a = db.scalar(select(Policy).where(Policy.tenant_id == tenant.id,
            Policy.policy_type == "employee_request"))
        assert client.post(f"/api/v1/policies/domain/employee_request/{policy_a.id}/activate").status_code == 404
        assert client.post(route + "/process").status_code == 404
        assert db.scalar(select(AuditLog).where(AuditLog.tenant_id == other.id,
            AuditLog.event_type == "security_operation_denied")) is not None
    finally:
        app.dependency_overrides.clear()
