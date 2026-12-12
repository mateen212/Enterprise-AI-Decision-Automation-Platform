"""API routes for tenant policy and manually staged domain workflows."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.audit.service import record_security_denial
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_tenant_id, get_current_user
from backend.app.identity.service import get_user_roles
from backend.app.models import BusinessRequest, User
from backend.app.requests.domain_workflows import (
    DomainPolicyError, DomainWorkflowError, DomainWorkflowForbidden,
    activate_domain_policy, execute_domain_mock, list_domain_policies,
    process_domain_request, provide_invoice_information, review_domain_request, upsert_domain_policy,
)

router = APIRouter(tags=["Domain Workflows"])
SUPPORTED = {"employee_request", "vendor_invoice", "operational_issue"}


class PolicyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(min_length=1, max_length=40)
    rules: dict


class ReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: str = Field(pattern=r"^(approve|reject|request_information)$")
    comment: str = Field(min_length=1, max_length=1000)


class InvoiceInformation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purchase_order: str = Field(min_length=1, max_length=120)


def _deny(db, tenant_id, actor, request_type, action, resource_id, reason, request_id=None):
    record_security_denial(db, tenant_id=tenant_id, actor_user_id=actor.id,
        resource_type=f"{request_type}_workflow", resource_id=resource_id,
        related_request_id=request_id, action=action, reason_code=reason,
        source="domain_workflow_api")


def _policy_json(policy):
    return {"id": str(policy.id), "version": policy.version, "rules": policy.rules,
        "active": policy.active, "effective_at": policy.effective_at,
        "expires_at": policy.expires_at, "activated_at": policy.activated_at,
        "deactivated_at": policy.deactivated_at}


def _map(error):
    if isinstance(error, DomainWorkflowForbidden):
        raise HTTPException(403, str(error)) from error
    if isinstance(error, DomainWorkflowError):
        raise HTTPException(409, str(error)) from error
    raise HTTPException(404, "Workflow resource not found") from error


def _check_type(db, tenant_id, actor, request_id, request_type, action):
    if request_type not in SUPPORTED:
        raise HTTPException(404, "Workflow resource not found")
    found = db.scalar(select(BusinessRequest.id).where(
        BusinessRequest.id == request_id,
        BusinessRequest.tenant_id == tenant_id,
        BusinessRequest.request_type == request_type,
    ))
    if found is None:
        _deny(db, tenant_id, actor, request_type, action, request_id, "not_found_or_cross_tenant")
        raise HTTPException(404, "Workflow resource not found")


@router.get("/api/v1/policies/domain/{request_type}")
def get_domain_policies(request_type: str, actor: User = Depends(get_current_user),
        tenant_id: UUID = Depends(get_current_tenant_id), db: Session = Depends(get_db)):
    if not set(get_user_roles(db, actor.id, tenant_id)).intersection({"admin", "decision_evaluator"}):
        _deny(db, tenant_id, actor, request_type, "policy_read", tenant_id, "forbidden")
        raise HTTPException(403, "Policy access is restricted")
    try:
        return [_policy_json(item) for item in list_domain_policies(db, tenant_id, request_type)]
    except DomainWorkflowError as error:
        raise HTTPException(404, str(error)) from error


@router.put("/api/v1/policies/domain/{request_type}")
def put_domain_policy(request_type: str, body: PolicyBody, actor: User = Depends(get_current_user),
        tenant_id: UUID = Depends(get_current_tenant_id), db: Session = Depends(get_db)):
    try:
        return _policy_json(upsert_domain_policy(db, tenant_id, actor.id, request_type, body.version, body.rules))
    except DomainWorkflowForbidden as error:
        _deny(db, tenant_id, actor, request_type, "policy_modify", tenant_id, "forbidden")
        _map(error)
    except DomainPolicyError as error:
        raise HTTPException(422, str(error)) from error
    except DomainWorkflowError as error:
        raise HTTPException(404, str(error)) from error


@router.post("/api/v1/policies/domain/{request_type}/{policy_id}/activate")
def post_domain_policy_activation(request_type: str, policy_id: UUID, actor: User = Depends(get_current_user),
        tenant_id: UUID = Depends(get_current_tenant_id), db: Session = Depends(get_db)):
    try:
        return _policy_json(activate_domain_policy(db, tenant_id, actor.id, request_type, policy_id))
    except DomainWorkflowForbidden as error:
        _deny(db, tenant_id, actor, request_type, "policy_activate", policy_id, "forbidden")
        _map(error)
    except LookupError as error:
        _deny(db, tenant_id, actor, request_type, "policy_activate", policy_id, "not_found_or_cross_tenant")
        _map(error)
    except DomainPolicyError as error:
        raise HTTPException(409, str(error)) from error
    except DomainWorkflowError as error:
        raise HTTPException(404, str(error)) from error


@router.post("/api/v1/domain-workflows/{request_type}/{request_id}/process")
def post_domain_processing(request_type: str, request_id: UUID, actor: User = Depends(get_current_user),
        tenant_id: UUID = Depends(get_current_tenant_id), db: Session = Depends(get_db)):
    try:
        _check_type(db, tenant_id, actor, request_id, request_type, "workflow_process")
        result = process_domain_request(db, tenant_id, actor.id, request_id)
        return result
    except DomainWorkflowForbidden as error:
        _deny(db, tenant_id, actor, request_type, "workflow_process", request_id, "forbidden", request_id)
        _map(error)
    except LookupError as error:
        _deny(db, tenant_id, actor, request_type, "workflow_process", request_id, "not_found_or_cross_tenant", request_id)
        _map(error)
    except DomainPolicyError as error:
        raise HTTPException(409, str(error)) from error
    except DomainWorkflowError as error:
        raise HTTPException(409, str(error)) from error


@router.post("/api/v1/domain-workflows/{request_type}/{request_id}/review")
def post_domain_review(request_type: str, request_id: UUID, body: ReviewBody,
        actor: User = Depends(get_current_user), tenant_id: UUID = Depends(get_current_tenant_id),
        db: Session = Depends(get_db)):
    try:
        _check_type(db, tenant_id, actor, request_id, request_type, "workflow_review")
        result = review_domain_request(db, tenant_id, actor.id, request_id, body.outcome, body.comment)
        return result
    except DomainWorkflowForbidden as error:
        _deny(db, tenant_id, actor, request_type, "workflow_review", request_id, "forbidden", request_id)
        _map(error)
    except LookupError as error:
        _deny(db, tenant_id, actor, request_type, "workflow_review", request_id, "not_found_or_cross_tenant", request_id)
        _map(error)
    except (DomainPolicyError, DomainWorkflowError) as error:
        raise HTTPException(409, str(error)) from error


@router.post("/api/v1/domain-workflows/{request_type}/{request_id}/execute-mock")
def post_domain_execute(request_type: str, request_id: UUID, actor: User = Depends(get_current_user),
        tenant_id: UUID = Depends(get_current_tenant_id), db: Session = Depends(get_db)):
    try:
        _check_type(db, tenant_id, actor, request_id, request_type, "workflow_execute")
        result = execute_domain_mock(db, tenant_id, actor.id, request_id)
        return result
    except DomainWorkflowForbidden as error:
        _deny(db, tenant_id, actor, request_type, "workflow_execute", request_id, "forbidden", request_id)
        _map(error)
    except LookupError as error:
        _deny(db, tenant_id, actor, request_type, "workflow_execute", request_id, "not_found_or_cross_tenant", request_id)
        _map(error)
    except (DomainPolicyError, DomainWorkflowError) as error:
        raise HTTPException(409, str(error)) from error


@router.patch("/api/v1/domain-workflows/vendor_invoice/{request_id}/information")
def patch_invoice_information(request_id: UUID, body: InvoiceInformation,
        actor: User = Depends(get_current_user), tenant_id: UUID = Depends(get_current_tenant_id),
        db: Session = Depends(get_db)):
    try:
        _check_type(db, tenant_id, actor, request_id, "vendor_invoice", "invoice_information")
        return provide_invoice_information(db, tenant_id, actor.id, request_id, body.purchase_order)
    except DomainWorkflowForbidden as error:
        _deny(db, tenant_id, actor, "vendor_invoice", "invoice_information", request_id, "forbidden", request_id)
        _map(error)
    except LookupError as error:
        _deny(db, tenant_id, actor, "vendor_invoice", "invoice_information", request_id, "not_found_or_cross_tenant", request_id)
        _map(error)
    except (DomainPolicyError, DomainWorkflowError) as error:
        raise HTTPException(409, str(error)) from error
