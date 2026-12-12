from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from backend.app.audit.service import record_security_denial
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_tenant_id, get_current_user
from backend.app.identity.service import get_user_roles
from backend.app.models import User
from backend.app.requests.financial_transactions import (
    FinancialPolicyError,
    FinancialWorkflowError,
    FinancialWorkflowForbidden,
    activate_financial_policy,
    execute_mock_financial_transaction,
    list_financial_policies,
    process_financial_transaction,
    review_financial_transaction,
    upsert_financial_policy,
)


router = APIRouter(tags=["Financial Transactions"])


class FinancialPolicyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(min_length=1, max_length=40)
    rules: dict


class FinancialReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: str = Field(pattern=r"^(approve|reject)$")
    comment: str = Field(min_length=1, max_length=1000)


def _denial(db, tenant_id, actor, resource_id, action, reason, *, request_id=None):
    record_security_denial(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor.id,
        resource_type="financial_policy" if "policy" in action else "financial_transaction",
        resource_id=resource_id,
        related_request_id=request_id,
        action=action,
        reason_code=reason,
        source="financial_transaction_api",
    )


def _policy_response(policy):
    return {
        "id": str(policy.id),
        "version": policy.version,
        "rules": policy.rules,
        "active": policy.active,
        "effective_at": policy.effective_at,
        "expires_at": policy.expires_at,
        "activated_at": policy.activated_at,
        "deactivated_at": policy.deactivated_at,
    }


def _translate(error):
    if isinstance(error, FinancialWorkflowForbidden):
        raise HTTPException(status_code=403, detail=str(error)) from error
    if isinstance(error, FinancialWorkflowError):
        raise HTTPException(status_code=409, detail=str(error)) from error
    raise HTTPException(status_code=404, detail="Financial transaction or policy not found") from error


@router.put("/api/v1/policies/financial-transactions")
def configure_financial_policy(
    body: FinancialPolicyCreate,
    actor: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    try:
        policy = upsert_financial_policy(db, tenant_id, actor.id, body.rules, body.version)
    except FinancialWorkflowForbidden as error:
        _denial(db, tenant_id, actor, tenant_id, "financial_policy_modify", "forbidden")
        _translate(error)
    except FinancialPolicyError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return _policy_response(policy)


@router.get("/api/v1/policies/financial-transactions")
def get_financial_policies(
    actor: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    if not set(get_user_roles(db, actor.id, tenant_id)).intersection({"admin", "decision_evaluator"}):
        _denial(db, tenant_id, actor, tenant_id, "financial_policy_read", "forbidden")
        raise HTTPException(status_code=403, detail="Financial policy access is restricted")
    return [_policy_response(policy) for policy in list_financial_policies(db, tenant_id)]


@router.post("/api/v1/policies/financial-transactions/{policy_id}/activate")
def activate_financial_policy_route(
    policy_id: UUID,
    actor: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    try:
        return _policy_response(activate_financial_policy(db, tenant_id, actor.id, policy_id))
    except FinancialWorkflowForbidden as error:
        _denial(db, tenant_id, actor, policy_id, "financial_policy_activate", "forbidden")
        _translate(error)
    except LookupError as error:
        _denial(db, tenant_id, actor, policy_id, "financial_policy_activate", "not_found_or_cross_tenant")
        _translate(error)
    except FinancialPolicyError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/api/v1/financial-transactions/{request_id}/process")
def process_financial_transaction_route(
    request_id: UUID,
    actor: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    try:
        return process_financial_transaction(db, tenant_id, actor.id, request_id)
    except FinancialWorkflowForbidden as error:
        _denial(db, tenant_id, actor, request_id, "financial_transaction_process", "forbidden", request_id=request_id)
        _translate(error)
    except LookupError as error:
        _denial(db, tenant_id, actor, request_id, "financial_transaction_process", "not_found_or_cross_tenant")
        _translate(error)
    except (FinancialWorkflowError, FinancialPolicyError) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/api/v1/financial-transactions/{request_id}/review")
def review_financial_transaction_route(
    request_id: UUID,
    body: FinancialReview,
    actor: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    try:
        return review_financial_transaction(db, tenant_id, actor.id, request_id, body.outcome, body.comment)
    except FinancialWorkflowForbidden as error:
        _denial(db, tenant_id, actor, request_id, "financial_transaction_review", "forbidden", request_id=request_id)
        _translate(error)
    except LookupError as error:
        _denial(db, tenant_id, actor, request_id, "financial_transaction_review", "not_found_or_cross_tenant")
        _translate(error)
    except (FinancialWorkflowError, FinancialPolicyError) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/api/v1/financial-transactions/{request_id}/execute-mock")
def execute_mock_financial_transaction_route(
    request_id: UUID,
    actor: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    try:
        return execute_mock_financial_transaction(db, tenant_id, actor.id, request_id)
    except FinancialWorkflowForbidden as error:
        _denial(db, tenant_id, actor, request_id, "financial_transaction_execute", "forbidden", request_id=request_id)
        _translate(error)
    except LookupError as error:
        _denial(db, tenant_id, actor, request_id, "financial_transaction_execute", "not_found_or_cross_tenant")
        _translate(error)
    except (FinancialWorkflowError, FinancialPolicyError) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
