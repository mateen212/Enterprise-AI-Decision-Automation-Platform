from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.decisions.service import (
    DecisionConflict,
    DecisionForbidden,
    DecisionNotFound,
    evaluate_purchase_decision,
    get_decision,
    list_approval_tasks,
    resolve_approval,
    upsert_purchase_policy,
    activate_purchase_policy,
    deactivate_purchase_policy,
    assign_approval,
    escalate_approval,
    cancel_approval,
    list_purchase_policies,
    upsert_complaint_policy,
    activate_complaint_policy,
    deactivate_complaint_policy,
    list_complaint_policies,
)
from datetime import datetime
from backend.app.db.session import get_db
from backend.app.audit.service import record_security_denial
from backend.app.identity.dependencies import (
    get_current_tenant_id,
    get_current_user,
)
from backend.app.identity.service import get_user_roles
from backend.app.models import ApprovalTask, BusinessRequest, Decision, Policy, User


router = APIRouter(prefix="/api/v1", tags=["Decisions and Approvals"])


class PolicyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = Field(min_length=1, max_length=40)
    rules: dict
    activate: bool = False
    effective_at: datetime | None = None
    expires_at: datetime | None = None


class PolicyActivate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    effective_at: datetime | None = None
    expires_at: datetime | None = None


class ComplaintPolicyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(min_length=1, max_length=40)
    rules: dict


class ApprovalAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assigned_to: UUID


class ApprovalResolve(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: str
    comments: str | None = Field(default=None, max_length=2000)


def _policy_response(policy: Policy) -> dict:
    return {
        "id": policy.id,
        "tenant_id": policy.tenant_id,
        "policy_type": policy.policy_type,
        "version": policy.version,
        "rules": policy.rules,
        "active": policy.active,
        "effective_at": policy.effective_at,
        "expires_at": policy.expires_at,
        "activated_at": policy.activated_at,
        "deactivated_at": policy.deactivated_at,
    }


def _decision_response(decision: Decision) -> dict:
    return {
        "id": decision.id,
        "tenant_id": decision.tenant_id,
        "request_id": decision.request_id,
        "workflow_run_id": decision.workflow_run_id,
        "outcome": decision.outcome,
        "rule_version": decision.rule_version,
        "explanation": decision.explanation,
        "decided_at": decision.decided_at,
    }


def _approval_response(approval: ApprovalTask, db: Session) -> dict:
    decision = db.scalar(select(Decision).where(
        Decision.tenant_id == approval.tenant_id,
        Decision.id == approval.decision_id,
    )) if approval.decision_id is not None else None
    request = db.scalar(select(BusinessRequest).where(
        BusinessRequest.tenant_id == approval.tenant_id,
        BusinessRequest.id == approval.request_id,
    ))
    rules = (decision.policy_snapshot or {}).get("rules", {}) if decision else {}
    return {
        "id": approval.id,
        "tenant_id": approval.tenant_id,
        "request_id": approval.request_id,
        "decision_id": approval.decision_id,
        "assigned_to": approval.assigned_to,
        "status": approval.status,
        "comments": approval.comments,
        "due_date": approval.due_date,
        "decision_actor_id": approval.decision_actor_id,
        "resolved_at": approval.resolved_at,
        "assigned_at": approval.assigned_at,
        "escalated_at": approval.escalated_at,
        "escalation_count": approval.escalation_count,
        "required_roles": rules.get("approval_roles", []),
        "request_owner_id": request.submitted_by if request else None,
    }


@router.put("/policies/purchase")
def configure_purchase_policy(
    body: PolicyCreate,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    roles = set(get_user_roles(db, current_user.id, tenant_id))
    if "admin" not in roles:
        raise HTTPException(status_code=403, detail="Tenant admin role is required")
    try:
        policy = upsert_purchase_policy(
            db,
            tenant_id,
            current_user.id,
            body.rules,
            body.version,
            effective_at=body.effective_at,
            expires_at=body.expires_at,
            activate=body.activate,
        )
    except DecisionConflict as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return _policy_response(policy)


@router.post("/policies/purchase/{policy_id}/activate")
def activate_policy(
    policy_id: UUID,
    body: PolicyActivate,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    if "admin" not in set(get_user_roles(db, current_user.id, tenant_id)):
        raise HTTPException(status_code=403, detail="Tenant admin role is required")
    try:
        policy = activate_purchase_policy(
            db,
            tenant_id,
            current_user.id,
            policy_id,
            effective_at=body.effective_at,
            expires_at=body.expires_at,
        )
    except DecisionNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except DecisionConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _policy_response(policy)


@router.post("/policies/purchase/{policy_id}/deactivate")
def deactivate_policy(
    policy_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    if "admin" not in set(get_user_roles(db, current_user.id, tenant_id)):
        raise HTTPException(status_code=403, detail="Tenant admin role is required")
    try:
        policy = deactivate_purchase_policy(
            db,
            tenant_id,
            current_user.id,
            policy_id,
        )
    except DecisionNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return _policy_response(policy)


@router.get("/policies/purchase")
def list_policies(
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    roles = set(get_user_roles(db, current_user.id, tenant_id))
    if not roles.intersection({"admin", "decision_evaluator"}):
        raise HTTPException(status_code=403, detail="Decision policy access is restricted")
    return [
        _policy_response(policy)
        for policy in list_purchase_policies(db, tenant_id)
    ]


@router.put("/policies/complaints")
def configure_complaint_policy(
    body: ComplaintPolicyCreate,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    try:
        policy = upsert_complaint_policy(db, tenant_id, current_user.id, body.rules, body.version)
    except DecisionForbidden as error:
        record_security_denial(
            db, tenant_id=tenant_id, actor_user_id=current_user.id,
            resource_type="complaint_policy", resource_id=tenant_id,
            action="complaint_policy_modify", reason_code="forbidden", source="policy_api",
        )
        raise HTTPException(status_code=403, detail=str(error)) from error
    except DecisionConflict as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return _policy_response(policy)


@router.post("/policies/complaints/{policy_id}/activate")
def activate_complaint_policy_route(
    policy_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    try:
        return _policy_response(activate_complaint_policy(db, tenant_id, current_user.id, policy_id))
    except DecisionForbidden as error:
        record_security_denial(
            db, tenant_id=tenant_id, actor_user_id=current_user.id,
            resource_type="complaint_policy", resource_id=policy_id,
            action="complaint_policy_activate", reason_code="forbidden", source="policy_api",
        )
        raise HTTPException(status_code=403, detail=str(error)) from error
    except DecisionNotFound as error:
        record_security_denial(
            db, tenant_id=tenant_id, actor_user_id=current_user.id,
            resource_type="complaint_policy", resource_id=policy_id,
            action="complaint_policy_activate", reason_code="not_found_or_cross_tenant", source="policy_api",
        )
        raise HTTPException(status_code=404, detail=str(error)) from error
    except DecisionConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/policies/complaints/{policy_id}/deactivate")
def deactivate_complaint_policy_route(
    policy_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    try:
        return _policy_response(deactivate_complaint_policy(db, tenant_id, current_user.id, policy_id))
    except DecisionForbidden as error:
        record_security_denial(
            db, tenant_id=tenant_id, actor_user_id=current_user.id,
            resource_type="complaint_policy", resource_id=policy_id,
            action="complaint_policy_deactivate", reason_code="forbidden", source="policy_api",
        )
        raise HTTPException(status_code=403, detail=str(error)) from error
    except DecisionNotFound as error:
        record_security_denial(
            db, tenant_id=tenant_id, actor_user_id=current_user.id,
            resource_type="complaint_policy", resource_id=policy_id,
            action="complaint_policy_deactivate", reason_code="not_found_or_cross_tenant", source="policy_api",
        )
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/policies/complaints")
def complaint_policies(
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    roles = set(get_user_roles(db, current_user.id, tenant_id))
    if not roles.intersection({"admin", "decision_evaluator"}):
        raise HTTPException(status_code=403, detail="Complaint policy access is restricted")
    return [_policy_response(policy) for policy in list_complaint_policies(db, tenant_id)]


@router.post("/decisions/purchase/{request_id}", status_code=201)
def evaluate_purchase(
    request_id: UUID,
    workflow_id: UUID | None = None,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    try:
        decision = evaluate_purchase_decision(
            db,
            tenant_id,
            request_id,
            actor_user_id=current_user.id,
            workflow_run_id=workflow_id,
        )
    except DecisionNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except DecisionForbidden as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except DecisionConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _decision_response(decision)


@router.get("/decisions/{decision_id}")
def retrieve_decision(
    decision_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    decision = get_decision(db, tenant_id, decision_id, current_user.id)
    if decision is None:
        raise HTTPException(status_code=404, detail="Decision not found")
    return _decision_response(decision)


@router.get("/approvals")
def get_approvals(
    status_value: str | None = None,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    if status_value is not None and status_value not in {
        "pending",
        "assigned",
        "escalated",
        "expired",
        "cancelled",
        "approved",
        "rejected",
    }:
        raise HTTPException(status_code=422, detail="Invalid approval status")
    roles = set(get_user_roles(db, current_user.id, tenant_id))
    tenant_wide = bool(roles.intersection({"admin", "decision_evaluator"}))
    tasks = list_approval_tasks(
        db, tenant_id, status_value, actor_user_id=current_user.id
    )
    return [
        _approval_response(task, db)
        if tenant_wide or task.assigned_to == current_user.id
        else {
            "id": task.id,
            "request_id": task.request_id,
            "status": task.status,
            "due_date": task.due_date,
            "resolved_at": task.resolved_at,
        }
        for task in tasks
    ]


@router.post("/approvals/{approval_id}/resolve")
def resolve_purchase_approval(
    approval_id: UUID,
    body: ApprovalResolve,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    roles = set(get_user_roles(db, current_user.id, tenant_id))
    try:
        approval = resolve_approval(
            db,
            tenant_id,
            approval_id,
            current_user.id,
            roles,
            body.outcome,
            body.comments,
        )
    except DecisionNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except DecisionForbidden as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except DecisionConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _approval_response(approval, db)


@router.post("/approvals/{approval_id}/assign")
def assign_purchase_approval(
    approval_id: UUID,
    body: ApprovalAssignment,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    roles = set(get_user_roles(db, current_user.id, tenant_id))
    try:
        approval = assign_approval(
            db,
            tenant_id,
            approval_id,
            current_user.id,
            roles,
            body.assigned_to,
        )
    except DecisionNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except DecisionForbidden as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except DecisionConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _approval_response(approval, db)


@router.post("/approvals/{approval_id}/escalate")
def escalate_purchase_approval(
    approval_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    roles = set(get_user_roles(db, current_user.id, tenant_id))
    try:
        approval = escalate_approval(
            db,
            tenant_id,
            approval_id,
            current_user.id,
            roles,
        )
    except DecisionNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except DecisionForbidden as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except DecisionConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _approval_response(approval, db)


@router.post("/approvals/{approval_id}/cancel")
def cancel_purchase_approval(
    approval_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    roles = set(get_user_roles(db, current_user.id, tenant_id))
    try:
        approval = cancel_approval(
            db,
            tenant_id,
            approval_id,
            current_user.id,
            roles,
        )
    except DecisionNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except DecisionForbidden as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except DecisionConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _approval_response(approval, db)
