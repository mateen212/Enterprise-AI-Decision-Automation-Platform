from uuid import uuid4
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from backend.app.db.base import Base
from backend.app.audit import service as audit_service
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_tenant_id, get_current_user
from backend.app.main import app
from backend.app.identity.service import get_or_create_role
from backend.app.api.routes.requests import RequestCreate
from backend.app.knowledge import service as knowledge_service
from backend.app.requests import complaints as complaint_service
from backend.app.models import (
    AuditLog,
    BusinessRequest,
    Policy,
    RequestEvent,
    Role,
    Tenant,
    User,
    UserRole,
)
from backend.app.requests.complaints import (
    ComplaintError,
    ComplaintForbidden,
    process_complaint,
    resolve_complaint,
    review_complaint,
)
from backend.app.decisions.service import (
    DecisionConflict,
    DecisionForbidden,
    activate_complaint_policy,
    deactivate_complaint_policy,
    evaluate_complaint_policy,
    upsert_complaint_policy,
)

import backend.app.models  # noqa: F401


@pytest.fixture
def complaint_db():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    with Session(engine) as db:
        tenant = Tenant(id=uuid4(), name="Complaint test", slug=f"test-{uuid4()}")
        other_tenant = Tenant(id=uuid4(), name="Other tenant", slug=f"other-{uuid4()}")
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
        default_policy = upsert_complaint_policy(db, tenant.id, admin.id, {
            "default_outcome": "require_human_review",
            "default_required_reviewer_roles": ["approver"],
            "default_allowed_resolution_actions": ["close_with_response", "escalate"],
            "rules": [],
        }, "v1")
        activate_complaint_policy(db, tenant.id, admin.id, default_policy.id)
        request = BusinessRequest(
            id=uuid4(), tenant_id=tenant.id, submitted_by=owner.id,
            request_type="customer_complaint", status="submitted",
            payload={
                "title": "Damaged item",
                "description": "The delivered product was broken and unusable.",
                "category_details": {"customer_reference": "case-123", "product_or_service": "widget"},
            },
        )
        db.add(request)
        db.commit()
        yield db, tenant, other_tenant, owner, evaluator, approver, admin, outsider, request
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def test_triage_classifies_prioritizes_retrieves_tenant_evidence_and_audits(complaint_db, monkeypatch):
    db, tenant, _, _, evaluator, _, _, _, request = complaint_db
    evidence = [{"document_id": uuid4(), "chunk_id": uuid4(), "title": "Returns policy", "version": "2"}]
    monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: evidence)
    result = process_complaint(db, tenant.id, evaluator.id, request.id)
    assert result["classification"] == "product_quality"
    assert result["priority"] == "high"
    assert result["recommendation"] == "require_human_review"
    assert result["knowledge_status"] == "retrieved"
    assert result["evidence"][0]["title"] == "Returns policy"
    assert request.status == "in_review"
    assert db.scalar(select(RequestEvent).where(RequestEvent.event_type == "complaint_processed"))
    assert db.scalar(select(AuditLog).where(AuditLog.action == "complaint_processed"))


def test_complaint_intake_rejects_missing_fields_and_invalid_payload():
    with pytest.raises(ValueError, match="category_details"):
        RequestCreate(request_type="customer_complaint", payload={
            "title": "Issue", "description": "A complaint with details", "category_details": {},
        })
    with pytest.raises(ValueError, match="description"):
        RequestCreate(request_type="customer_complaint", payload={
            "title": "Issue", "description": "", "category_details": {
                "customer_reference": "case-123", "product_or_service": "widget",
            },
        })


def test_knowledge_failure_still_routes_to_human_review(complaint_db, monkeypatch):
    db, tenant, _, _, evaluator, _, _, _, request = complaint_db

    def unavailable(*args, **kwargs):
        raise knowledge_service.EmbeddingUnavailable("unavailable")

    monkeypatch.setattr(complaint_service, "retrieve_chunks", unavailable)
    result = process_complaint(db, tenant.id, evaluator.id, request.id)
    assert result["knowledge_status"] == "unavailable"
    assert result["recommendation"] == "require_human_review"
    assert request.status == "in_review"


def test_complaint_policy_match_and_required_evidence_change_the_decision(complaint_db, monkeypatch):
    db, tenant, _, _, evaluator, _, admin, _, request = complaint_db
    policy = upsert_complaint_policy(db, tenant.id, admin.id, {
        "default_outcome": "require_human_review",
        "default_required_reviewer_roles": ["approver"],
        "default_allowed_resolution_actions": ["close_with_response", "escalate"],
        "rules": [{
            "id": "high_product", "when": {"categories": ["product_quality"], "priorities": ["high"]},
            "outcome": "escalate", "required_reviewer_roles": ["approver"],
            "allowed_resolution_actions": ["escalate"], "required_evidence": ["receipt"],
            "explanation": "High product complaints require evidence and escalation.",
        }],
    }, "v2")
    activate_complaint_policy(db, tenant.id, admin.id, policy.id)
    monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: [])
    result = process_complaint(db, tenant.id, evaluator.id, request.id)
    assert result["policy_status"] == "evaluated"
    assert result["policy_version"] == "v2"
    assert result["policy_evaluation"]["matched_rule_id"] == "high_product"
    assert result["decision"] == "request_information"
    assert result["policy_evaluation"]["missing_evidence"] == ["receipt"]


def test_policy_required_evidence_blocks_approval_until_supplied(complaint_db, monkeypatch):
    db, tenant, _, _, evaluator, approver, admin, _, request = complaint_db
    request.payload = {**request.payload, "category_details": {
        **request.payload["category_details"], "evidence": ["receipt"],
    }}
    db.commit()
    policy = upsert_complaint_policy(db, tenant.id, admin.id, {
        "default_outcome": "require_human_review",
        "default_required_reviewer_roles": ["approver"],
        "default_allowed_resolution_actions": ["close_with_response", "escalate"],
        "rules": [{
            "id": "evidence_required", "when": {"priorities": ["high"]},
            "outcome": "require_human_review", "required_reviewer_roles": ["approver"],
            "allowed_resolution_actions": ["close_with_response"],
            "required_evidence": ["receipt"], "explanation": "Receipt required.",
        }],
    }, "v2")
    activate_complaint_policy(db, tenant.id, admin.id, policy.id)
    monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: [])
    result = process_complaint(db, tenant.id, evaluator.id, request.id)
    assert result["decision"] == "require_human_review"
    assert result["policy_evaluation"]["missing_evidence"] == []


def test_resolution_actions_and_escalation_are_enforced(complaint_db, monkeypatch):
    db, tenant, _, _, evaluator, approver, admin, _, request = complaint_db
    policy = upsert_complaint_policy(db, tenant.id, admin.id, {
        "default_outcome": "require_human_review",
        "default_required_reviewer_roles": ["approver"],
        "default_allowed_resolution_actions": ["close_with_response", "escalate"],
        "rules": [{
            "id": "high_escalation", "when": {"priorities": ["high"]},
            "outcome": "escalate", "required_reviewer_roles": ["approver"],
            "allowed_resolution_actions": ["escalate"], "explanation": "Escalate high priority complaints.",
        }],
    }, "v2")
    activate_complaint_policy(db, tenant.id, admin.id, policy.id)
    monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: [])
    result = process_complaint(db, tenant.id, evaluator.id, request.id)
    assert result["decision"] == "escalate"
    review_complaint(db, tenant.id, approver.id, request.id, "approve", "Escalation approved")
    with pytest.raises(ComplaintError, match="prohibited by policy"):
        resolve_complaint(db, tenant.id, approver.id, request.id, "close_with_response", "No")
    resolved = resolve_complaint(db, tenant.id, approver.id, request.id, "escalate", "Escalated")
    assert resolved["action"] == "escalate"
    assert resolved["status"] == "in_review"
    assert resolved["escalation_status"] == "escalated"
    assert request.status == "in_review"
    event = db.scalar(select(RequestEvent).where(RequestEvent.event_type == "complaint_escalated"))
    assert event.event_data["escalation_status"] == "escalated"
    audit = db.scalar(select(AuditLog).where(AuditLog.event_type == "complaint_escalated"))
    assert audit.outcome == "escalated"
    with pytest.raises(ComplaintError, match="already been escalated"):
        resolve_complaint(db, tenant.id, approver.id, request.id, "escalate", "Duplicate escalation")


def test_authorized_reviewer_cannot_escalate_when_policy_prohibits_it(complaint_db, monkeypatch):
    db, tenant, _, _, evaluator, approver, admin, _, request = complaint_db
    policy = upsert_complaint_policy(db, tenant.id, admin.id, {
        "default_outcome": "require_human_review",
        "default_required_reviewer_roles": ["approver"],
        "default_allowed_resolution_actions": ["close_with_response"],
        "rules": [],
    }, "v2")
    activate_complaint_policy(db, tenant.id, admin.id, policy.id)
    monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: [])
    process_complaint(db, tenant.id, evaluator.id, request.id)
    review_complaint(db, tenant.id, approver.id, request.id, "approve", "Ready for permitted resolution")
    with pytest.raises(ComplaintError, match="prohibited by policy"):
        resolve_complaint(db, tenant.id, approver.id, request.id, "escalate", "Policy does not allow escalation")
    assert not db.scalar(select(RequestEvent).where(RequestEvent.event_type == "complaint_escalated"))


def test_missing_or_invalid_policy_fails_closed(complaint_db, monkeypatch):
    db, tenant, _, _, evaluator, _, admin, _, request = complaint_db
    current = db.scalar(select(Policy).where(Policy.tenant_id == tenant.id, Policy.active.is_(True)))
    deactivate_complaint_policy(db, tenant.id, admin.id, current.id)
    monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: [])
    with pytest.raises(ComplaintError, match="No effective active"):
        process_complaint(db, tenant.id, evaluator.id, request.id)
    assert request.status == "submitted"
    assert not db.scalar(select(RequestEvent).where(RequestEvent.event_type == "complaint_processed"))
    current.active = True
    current.rules = {"unknown": True}
    db.commit()
    with pytest.raises(ComplaintError, match="unsupported or missing"):
        process_complaint(db, tenant.id, evaluator.id, request.id)


def test_policy_management_requires_admin_and_versions_are_immutable(complaint_db):
    db, tenant, _, owner, _, _, admin, _, _ = complaint_db
    rules = {
        "default_outcome": "require_human_review",
        "default_required_reviewer_roles": ["approver"],
        "default_allowed_resolution_actions": ["close_with_response"],
        "rules": [],
    }
    with pytest.raises(DecisionForbidden):
        upsert_complaint_policy(db, tenant.id, owner.id, rules, "v2")
    policy = upsert_complaint_policy(db, tenant.id, admin.id, rules, "v2")
    with pytest.raises(DecisionConflict, match="immutable"):
        upsert_complaint_policy(db, tenant.id, admin.id, {
            **rules, "default_outcome": "reject", "default_allowed_resolution_actions": [],
        }, "v2")
    assert policy.version == "v2"


def test_policy_cannot_grant_an_approver_role_the_admin_role(complaint_db, monkeypatch):
    db, tenant, _, _, evaluator, approver, admin, _, request = complaint_db
    policy = upsert_complaint_policy(db, tenant.id, admin.id, {
        "default_outcome": "require_human_review", "default_required_reviewer_roles": ["admin"],
        "default_allowed_resolution_actions": ["close_with_response"], "rules": [],
    }, "v2")
    activate_complaint_policy(db, tenant.id, admin.id, policy.id)
    monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: [])
    process_complaint(db, tenant.id, evaluator.id, request.id)
    with pytest.raises(ComplaintForbidden, match="policy-required reviewer role"):
        review_complaint(db, tenant.id, approver.id, request.id, "approve", "Not authorized by role")
    assert review_complaint(db, tenant.id, admin.id, request.id, "approve", "Authorized by actual admin role")["outcome"] == "approve"


def test_policy_supersession_requires_reprocessing_before_review(complaint_db, monkeypatch):
    db, tenant, _, _, evaluator, approver, admin, _, request = complaint_db
    monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: [])
    process_complaint(db, tenant.id, evaluator.id, request.id)
    old_policy = db.scalar(select(Policy).where(Policy.tenant_id == tenant.id, Policy.active.is_(True)))
    new_policy = upsert_complaint_policy(db, tenant.id, admin.id, {
        "default_outcome": "require_human_review", "default_required_reviewer_roles": ["approver"],
        "default_allowed_resolution_actions": ["close_with_response"], "rules": [],
    }, "v2")
    activate_complaint_policy(db, tenant.id, admin.id, new_policy.id)
    with pytest.raises(ComplaintError, match="policy changed"):
        review_complaint(db, tenant.id, approver.id, request.id, "approve", "Stale policy")
    updated = process_complaint(db, tenant.id, evaluator.id, request.id)
    assert updated["policy_version"] == "v2"
    assert old_policy.active is False


def test_prior_policy_approval_cannot_authorize_resolution_after_reprocessing(complaint_db, monkeypatch):
    db, tenant, _, _, evaluator, approver, admin, _, request = complaint_db
    monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: [])
    process_complaint(db, tenant.id, evaluator.id, request.id)
    review_complaint(db, tenant.id, approver.id, request.id, "approve", "Approved under v1")
    new_policy = upsert_complaint_policy(db, tenant.id, admin.id, {
        "default_outcome": "require_human_review", "default_required_reviewer_roles": ["approver"],
        "default_allowed_resolution_actions": ["close_with_response"], "rules": [],
    }, "v2")
    activate_complaint_policy(db, tenant.id, admin.id, new_policy.id)
    assert db.scalar(select(Policy).where(Policy.tenant_id == tenant.id, Policy.active.is_(True))).version == "v2"
    process_complaint(db, tenant.id, evaluator.id, request.id)
    with pytest.raises(ComplaintError, match="approved, in-review"):
        resolve_complaint(db, tenant.id, approver.id, request.id, "close_with_response", "Stale approval")


def test_policy_evaluation_is_tenant_specific(complaint_db):
    db, tenant, tenant_b, _, _, _, _, outsider, request = complaint_db
    admin_role = db.scalar(select(Role).where(Role.name == "admin"))
    db.add(UserRole(tenant_id=tenant_b.id, user_id=outsider.id, role_id=admin_role.id))
    db.flush()
    policy_b = upsert_complaint_policy(db, tenant_b.id, outsider.id, {
        "default_outcome": "reject", "default_required_reviewer_roles": ["approver"],
        "default_allowed_resolution_actions": [], "rules": [],
    }, "v1")
    activate_complaint_policy(db, tenant_b.id, outsider.id, policy_b.id)
    context = {"classification": "product_quality", "priority": "high", "category_details": request.payload["category_details"]}
    result_a = evaluate_complaint_policy(db, tenant.id, context)
    result_b = evaluate_complaint_policy(db, tenant_b.id, context)
    assert result_a["policy_id"] != result_b["policy_id"]
    assert result_a["outcome"] == "require_human_review"
    assert result_b["outcome"] == "reject"


def test_reject_block_resolution_and_internal_processing_outcomes(complaint_db, monkeypatch):
    db, tenant, _, owner, evaluator, approver, admin, _, request = complaint_db
    monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: [])
    reject_policy = upsert_complaint_policy(db, tenant.id, admin.id, {
        "default_outcome": "reject", "default_required_reviewer_roles": ["approver"],
        "default_allowed_resolution_actions": [], "rules": [],
    }, "v2")
    activate_complaint_policy(db, tenant.id, admin.id, reject_policy.id)
    rejected = process_complaint(db, tenant.id, evaluator.id, request.id)
    assert rejected["decision"] == "reject"
    assert request.status == "rejected"

    blocked_request = BusinessRequest(
        id=uuid4(), tenant_id=tenant.id, submitted_by=owner.id,
        request_type="customer_complaint", status="submitted",
        payload={"title": "Another issue", "description": "A service question", "category_details": {
            "customer_reference": "case-456", "product_or_service": "service",
        }},
    )
    db.add(blocked_request)
    block_policy = upsert_complaint_policy(db, tenant.id, admin.id, {
        "default_outcome": "block_resolution", "default_required_reviewer_roles": ["approver"],
        "default_allowed_resolution_actions": [], "rules": [],
    }, "v3")
    activate_complaint_policy(db, tenant.id, admin.id, block_policy.id)
    blocked = process_complaint(db, tenant.id, evaluator.id, blocked_request.id)
    assert blocked["decision"] == "block_resolution"
    review_complaint(db, tenant.id, approver.id, blocked_request.id, "request_information", "Need more context")
    with pytest.raises(ComplaintError, match="blocks complaint resolution"):
        resolve_complaint(db, tenant.id, approver.id, blocked_request.id, "escalate", "No")

    internal_request = BusinessRequest(
        id=uuid4(), tenant_id=tenant.id, submitted_by=owner.id,
        request_type="customer_complaint", status="submitted",
        payload={"title": "Minor question", "description": "A routine service question", "category_details": {
            "customer_reference": "case-789", "product_or_service": "service",
        }},
    )
    db.add(internal_request)
    internal_policy = upsert_complaint_policy(db, tenant.id, admin.id, {
        "default_outcome": "allow_internal_processing", "default_required_reviewer_roles": ["approver"],
        "default_allowed_resolution_actions": ["close_with_response"], "rules": [],
    }, "v4")
    activate_complaint_policy(db, tenant.id, admin.id, internal_policy.id)
    internal = process_complaint(db, tenant.id, evaluator.id, internal_request.id)
    assert internal["requires_human_review"] is False
    done = resolve_complaint(db, tenant.id, approver.id, internal_request.id, "close_with_response", "Internal answer sent")
    assert done["status"] == "completed"


def test_priority_severity_product_and_customer_impact_conditions(complaint_db):
    db, tenant, _, _, _, _, admin, _, request = complaint_db
    policy = upsert_complaint_policy(db, tenant.id, admin.id, {
        "default_outcome": "require_human_review", "default_required_reviewer_roles": ["approver"],
        "default_allowed_resolution_actions": ["close_with_response"],
        "rules": [{
            "id": "critical_widget_impact", "when": {
                "categories": ["product_quality"], "priorities": ["critical"],
                "severities": ["critical"], "product_or_service": ["widget"],
                "customer_impact_min": 4,
            }, "outcome": "reject", "required_reviewer_roles": ["approver"],
            "allowed_resolution_actions": [],
        }],
    }, "v2")
    activate_complaint_policy(db, tenant.id, admin.id, policy.id)
    context = {"classification": "product_quality", "priority": "critical", "category_details": {
        "product_or_service": "Widget", "severity": "critical", "customer_impact": 4,
    }}
    matched = evaluate_complaint_policy(db, tenant.id, context)
    assert matched["outcome"] == "reject"
    assert matched["matched_rule_id"] == "critical_widget_impact"
    context["category_details"]["customer_impact"] = 3
    non_matching = evaluate_complaint_policy(db, tenant.id, context)
    assert non_matching["outcome"] == "require_human_review"
    assert non_matching["matched_rule_id"] is None


def test_complaint_policy_http_management_is_tenant_admin_only(complaint_db):
    db, tenant, _, owner, _, _, admin, _, _ = complaint_db
    current = {"user": owner}

    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: current["user"]
    app.dependency_overrides[get_current_tenant_id] = lambda: tenant.id
    try:
        client = TestClient(app)
        rules = {
            "default_outcome": "require_human_review",
            "default_required_reviewer_roles": ["approver"],
            "default_allowed_resolution_actions": ["close_with_response"],
            "rules": [],
        }
        denied = client.put("/api/v1/policies/complaints", json={"version": "v2", "rules": rules})
        assert denied.status_code == 403
        current["user"] = admin
        created = client.put("/api/v1/policies/complaints", json={"version": "v2", "rules": rules})
        assert created.status_code == 200
        activated = client.post(f"/api/v1/policies/complaints/{created.json()['id']}/activate")
        assert activated.status_code == 200
        assert activated.json()["active"] is True
        assert any(row["version"] == "v2" for row in client.get("/api/v1/policies/complaints").json())
        assert db.scalar(select(AuditLog).where(AuditLog.action == "complaint_policy_activated"))
    finally:
        app.dependency_overrides.clear()


def test_complaint_policy_dashboard_uses_configure_route_method():
    response = TestClient(app).get("/dashboard/app.js")
    assert response.status_code == 200
    assert 'api("/api/v1/policies/complaints", { ...json({ version: $("complaint-policy-version").value, rules }), method: "PUT" })' in response.text


def test_dashboard_hands_off_all_manual_workflows_and_lists_assigned_approvals():
    client = TestClient(app)
    html = client.get("/dashboard/").text
    script = client.get("/dashboard/app.js").text

    assert "Customer complaint · manual policy workflow" in html
    assert "Financial transaction · manual policy workflow" in html
    assert "Employee request · manual policy workflow" in html
    assert "Vendor invoice · manual policy workflow" in html
    assert "Operational issue · manual policy workflow" in html
    assert 'api("/api/v1/approvals").then(rows => rows.filter(row => ["pending", "assigned"].includes(row.status)))' in script
    assert 'api("/api/v1/approvals?status_value=pending")' not in script
    assert "manual_employee_review" in script
    assert "manual_invoice_review" in script
    assert "manual_incident_review" in script
    assert "no automated workflow is configured" not in script


def test_dashboard_workflow_actions_use_accessible_dialogs_instead_of_native_prompts():
    client = TestClient(app)
    html = client.get("/dashboard/").text
    script = client.get("/dashboard/app.js").text

    assert '<dialog id="workflow-action-dialog"' in html
    assert 'aria-labelledby="workflow-action-title"' in html
    assert "function runWorkflowDialog(config, action)" in script
    assert "form.reportValidity()" in script
    assert 'submit.textContent = "Submitting…"' in script
    assert 'role="alert" aria-live="assertive"' in html
    assert 'prompt("Review comment (required):")' not in script
    assert 'prompt("Resolution note (required):")' not in script
    assert 'prompt("Enter the requested purchase-order reference:")' not in script
    assert 'confirm("Execute the mock purchase-order action?")' not in script
    assert 'json({ outcome, comments: values.comments })' in script


def test_owner_cannot_review_or_resolve_and_cross_tenant_is_hidden(complaint_db, monkeypatch):
    db, tenant, other_tenant, owner, evaluator, _, _, outsider, request = complaint_db
    monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: [])
    with pytest.raises(ComplaintForbidden):
        process_complaint(db, tenant.id, owner.id, request.id)
    process_complaint(db, tenant.id, evaluator.id, request.id)
    with pytest.raises(ComplaintForbidden):
        review_complaint(db, tenant.id, owner.id, request.id, "approve", "Looks good")
    with pytest.raises(ComplaintForbidden):
        resolve_complaint(db, tenant.id, owner.id, request.id, "close_with_response", "Resolved")
    with pytest.raises(LookupError):
        process_complaint(db, other_tenant.id, outsider.id, request.id)


def test_review_then_resolution_records_completion_and_blocks_invalid_transitions(complaint_db, monkeypatch):
    db, tenant, _, owner, evaluator, approver, _, _, request = complaint_db
    monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: [])
    process_complaint(db, tenant.id, evaluator.id, request.id)
    review = review_complaint(db, tenant.id, approver.id, request.id, "approve", "Policy supports a remedy")
    assert review["status"] == "in_review"
    resolved = resolve_complaint(db, tenant.id, approver.id, request.id, "close_with_response", "Replacement issued")
    assert resolved["status"] == "completed"
    assert db.scalar(select(RequestEvent).where(RequestEvent.event_type == "complaint_resolved"))
    assert db.scalar(select(AuditLog).where(AuditLog.action == "complaint_resolved"))
    with pytest.raises(ComplaintError):
        resolve_complaint(db, tenant.id, approver.id, request.id, "close_with_response", "Duplicate")
    with pytest.raises(ComplaintForbidden):
        review_complaint(db, tenant.id, owner.id, request.id, "approve", "Self review")


def test_rejected_complaint_cannot_be_resolved(complaint_db, monkeypatch):
    db, tenant, _, _, evaluator, approver, _, _, request = complaint_db
    monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: [])
    process_complaint(db, tenant.id, evaluator.id, request.id)
    result = review_complaint(db, tenant.id, approver.id, request.id, "reject", "Outside policy")
    assert result["status"] == "rejected"
    with pytest.raises(ComplaintError):
        resolve_complaint(db, tenant.id, approver.id, request.id, "close_with_response", "Done")


def test_request_information_does_not_authorize_resolution_or_reprocessing(complaint_db, monkeypatch):
    db, tenant, _, _, evaluator, approver, _, _, request = complaint_db
    monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: [])
    process_complaint(db, tenant.id, evaluator.id, request.id)
    with pytest.raises(ComplaintError):
        process_complaint(db, tenant.id, evaluator.id, request.id)
    review_complaint(db, tenant.id, approver.id, request.id, "request_information", "Need proof of purchase")
    with pytest.raises(ComplaintError):
        resolve_complaint(db, tenant.id, approver.id, request.id, "close_with_response", "Done")


def test_complaint_api_lifecycle_and_dashboard_history(complaint_db, monkeypatch):
    db, tenant, _, _, evaluator, approver, _, _, request = complaint_db
    monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: [])
    current = {"user": evaluator}

    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: current["user"]
    app.dependency_overrides[get_current_tenant_id] = lambda: tenant.id
    try:
        client = TestClient(app)
        processed = client.post(f"/api/v1/complaints/{request.id}/process", json={})
        assert processed.status_code == 200
        assert processed.json()["priority"] == "high"
        current["user"] = approver
        reviewed = client.post(
            f"/api/v1/complaints/{request.id}/review",
            json={"outcome": "approve", "comment": "Approved remedy"},
        )
        assert reviewed.status_code == 200, reviewed.text
        resolved = client.post(
            f"/api/v1/complaints/{request.id}/resolve",
            json={"action": "close_with_response", "comment": "Replacement issued"},
        )
        assert resolved.status_code == 200
        detail = client.get(f"/api/v1/dashboard/requests/{request.id}")
        assert [event["event_type"] for event in detail.json()["events"]][-3:] == [
            "complaint_processed", "complaint_reviewed", "complaint_resolved",
        ]
        assert detail.json()["request"]["status"] == "completed"
    finally:
        app.dependency_overrides.clear()


def test_denied_api_operations_are_audited_in_actor_tenant_only(complaint_db, monkeypatch):
    db, tenant, tenant_b, owner, evaluator, _, admin, outsider, request = complaint_db
    monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: [])
    current = {"user": evaluator}
    current_tenant = {"id": tenant.id}

    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: current["user"]
    app.dependency_overrides[get_current_tenant_id] = lambda: current_tenant["id"]
    try:
        client = TestClient(app)
        process_complaint(db, tenant.id, evaluator.id, request.id)

        current["user"] = owner
        policy_rules = {
            "default_outcome": "require_human_review",
            "default_required_reviewer_roles": ["approver"],
            "default_allowed_resolution_actions": ["close_with_response"],
            "rules": [],
        }
        policy_denied = client.put(
            "/api/v1/policies/complaints",
            json={"version": "v2", "rules": policy_rules},
        )
        assert policy_denied.status_code == 403
        review_denied = client.post(
            f"/api/v1/complaints/{request.id}/review",
            json={"outcome": "approve", "comment": "Owner cannot approve"},
        )
        assert review_denied.status_code == 403
        resolution_denied = client.post(
            f"/api/v1/complaints/{request.id}/resolve",
            json={"action": "escalate", "comment": "Owner cannot escalate"},
        )
        assert resolution_denied.status_code == 403

        owner_events = db.scalars(select(AuditLog).where(
            AuditLog.tenant_id == tenant.id,
            AuditLog.actor_user_id == owner.id,
            AuditLog.event_type == "security_operation_denied",
        )).all()
        assert len(owner_events) == 3
        assert {row.outcome for row in owner_events} == {"denied"}
        assert all(row.created_at and row.entity_type == "security_attempt" for row in owner_events)
        actions = {row.metadata_json["action"] for row in owner_events}
        assert actions == {"complaint_policy_modify", "complaint_review", "complaint_resolution"}
        assert all(row.metadata_json["resource_type"] in {"complaint", "complaint_policy"} for row in owner_events)
        assert {row.request_id for row in owner_events if row.metadata_json["resource_type"] == "complaint"} == {request.id}

        admin_role = db.scalar(select(Role).where(Role.name == "admin"))
        db.add(UserRole(tenant_id=tenant_b.id, user_id=outsider.id, role_id=admin_role.id))
        db.commit()
        current["user"] = outsider
        current_tenant["id"] = tenant_b.id
        hidden_detail = client.get(f"/api/v1/dashboard/requests/{request.id}")
        assert hidden_detail.status_code == 404
        hidden_processing = client.post(f"/api/v1/complaints/{request.id}/process", json={})
        assert hidden_processing.status_code == 404
        cross_tenant_policy = client.post(f"/api/v1/policies/complaints/{db.scalar(select(Policy).where(Policy.tenant_id == tenant.id, Policy.active.is_(True))).id}/activate")
        assert cross_tenant_policy.status_code == 404

        beta_events = db.scalars(select(AuditLog).where(
            AuditLog.tenant_id == tenant_b.id,
            AuditLog.actor_user_id == outsider.id,
            AuditLog.event_type == "security_operation_denied",
        )).all()
        assert len(beta_events) == 3
        assert all(row.request_id is None for row in beta_events)
        assert all(row.metadata_json.get("tenant_id") is None for row in beta_events)
        assert all(row.entity_id == request.id or row.entity_type == "security_attempt" for row in beta_events)
        assert not db.scalar(select(AuditLog).where(
            AuditLog.tenant_id == tenant.id,
            AuditLog.actor_user_id == outsider.id,
            AuditLog.event_type == "security_operation_denied",
        ))
    finally:
        app.dependency_overrides.clear()


def test_denial_audit_failure_preserves_forbidden_response(complaint_db, monkeypatch):
    db, tenant, _, owner, _, _, _, _, _ = complaint_db
    current = {"user": owner}

    def override_db():
        yield db

    def audit_failure(*args, **kwargs):
        raise RuntimeError("synthetic audit store outage")

    monkeypatch.setattr(audit_service, "append_audit_event", audit_failure)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: current["user"]
    app.dependency_overrides[get_current_tenant_id] = lambda: tenant.id
    try:
        response = TestClient(app).put("/api/v1/policies/complaints", json={
            "version": "v2",
            "rules": {
                "default_outcome": "require_human_review",
                "default_required_reviewer_roles": ["approver"],
                "default_allowed_resolution_actions": ["close_with_response"],
                "rules": [],
            },
        })
        assert response.status_code == 403
        assert not db.scalar(select(AuditLog).where(AuditLog.event_type == "security_operation_denied"))
    finally:
        app.dependency_overrides.clear()


def test_complaint_intake_handoff_escalation_and_dashboard_consistency(complaint_db, monkeypatch):
    db, tenant, _, owner, evaluator, approver, admin, _, _ = complaint_db
    current = {"user": owner}

    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: current["user"]
    app.dependency_overrides[get_current_tenant_id] = lambda: tenant.id
    try:
        client = TestClient(app)
        created = client.post("/api/v1/requests", json={
            "request_type": "customer_complaint",
            "payload": {
                "title": "Synthetic escalation intake",
                "description": "Synthetic safety injury complaint",
                "category_details": {
                    "customer_reference": "case-synthetic-phase4",
                    "product_or_service": "Synthetic device",
                    "severity": "critical",
                    "customer_impact": 5,
                    "evidence": [],
                },
            },
        })
        assert created.status_code == 201
        request_id = created.json()["id"]
        assert created.json()["status"] == "submitted"
        assert created.json()["workflow_support"] == "manual_complaint_triage"

        monkeypatch.setattr(complaint_service, "retrieve_chunks", lambda *args, **kwargs: (
            (_ for _ in ()).throw(knowledge_service.EmbeddingUnavailable(
                "Embedding model is not available in the local cache while offline mode is enabled"
            ))
        ))
        current["user"] = evaluator
        processed = client.post(f"/api/v1/complaints/{request_id}/process", json={})
        assert processed.status_code == 200
        assert processed.json()["status"] == "in_review"
        assert processed.json()["knowledge_status"] == "unavailable"
        assert "local cache" in processed.json()["knowledge_error"]

        current["user"] = approver
        reviewed = client.post(f"/api/v1/complaints/{request_id}/review", json={
            "outcome": "approve", "comment": "Synthetic escalation reviewed",
        })
        assert reviewed.status_code == 200
        escalated = client.post(f"/api/v1/complaints/{request_id}/resolve", json={
            "action": "escalate", "comment": "Escalate to specialist queue",
        })
        assert escalated.status_code == 200
        assert escalated.json()["status"] == "in_review"
        assert escalated.json()["escalation_status"] == "escalated"

        current["user"] = admin
        detail = client.get(f"/api/v1/dashboard/requests/{request_id}")
        assert detail.status_code == 200
        assert detail.json()["request"]["status"] == "in_review"
        assert detail.json()["request"]["escalation_status"] == "escalated"
        assert detail.json()["events"][-1]["event_type"] == "complaint_escalated"
        audit_events = client.get(f"/api/v1/audit?request_id={request_id}").json()["items"]
        escalation_audit = next(row for row in audit_events if row["event_type"] == "complaint_escalated")
        assert escalation_audit["outcome"] == "escalated"
        assert escalation_audit["actor_user_id"] == str(approver.id)

        listed = client.get("/api/v1/dashboard/requests").json()["items"]
        row = next(item for item in listed if item["id"] == request_id)
        assert row["status"] == "in_review" and row["escalation_status"] == "escalated"
        script = client.get("/dashboard/app.js").text
        assert "category workflow is not available yet" not in script
        assert "manual_complaint_triage" in script
        assert "Complaint triage failed" in script
        assert "/api/v1/complaints/${encodeURIComponent(requestId)}/process" in script

        current["user"] = approver
        closed = client.post(f"/api/v1/complaints/{request_id}/resolve", json={
            "action": "close_with_response", "comment": "Synthetic response after escalation",
        })
        assert closed.status_code == 200
        assert closed.json()["status"] == "completed"
        assert closed.json()["escalation_status"] == "escalated"
        current["user"] = admin
        final_detail = client.get(f"/api/v1/dashboard/requests/{request_id}").json()
        assert final_detail["request"]["status"] == "completed"
        assert final_detail["request"]["escalation_status"] == "escalated"
        final_audit = client.get(f"/api/v1/audit?request_id={request_id}").json()["items"]
        final_resolution = next(row for row in final_audit if row["event_type"] == "complaint_resolved")
        assert final_resolution["outcome"] == "completed"
        assert final_resolution["metadata"]["escalation_status"] == "escalated"
    finally:
        app.dependency_overrides.clear()


def test_embedding_model_honors_local_only_and_reports_cache_miss(monkeypatch):
    settings = SimpleNamespace(
        embedding_model_name="sentence-transformers/all-MiniLM-L6-v2",
        embedding_cache_dir="/synthetic/model-cache",
        embedding_local_files_only=True,
    )
    monkeypatch.setattr(knowledge_service, "get_settings", lambda: settings)
    constructor = {}

    class CachedModel:
        def __init__(self, model_name, **kwargs):
            constructor["model_name"] = model_name
            constructor.update(kwargs)

    knowledge_service._embedding_model.cache_clear()
    monkeypatch.setattr(knowledge_service, "SentenceTransformer", CachedModel)
    try:
        knowledge_service._embedding_model()
        assert constructor["local_files_only"] is True
        assert constructor["cache_folder"] == settings.embedding_cache_dir
    finally:
        knowledge_service._embedding_model.cache_clear()

    class MissingModel:
        def __init__(self, *args, **kwargs):
            raise OSError("synthetic cache miss")

    monkeypatch.setattr(knowledge_service, "SentenceTransformer", MissingModel)
    with pytest.raises(knowledge_service.EmbeddingUnavailable, match="local cache"):
        knowledge_service.embed_texts(["synthetic offline query"])
    knowledge_service._embedding_model.cache_clear()
