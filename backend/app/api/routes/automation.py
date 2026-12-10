from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from backend.app.automation.mock_purchase_order import (
    ActionConflict,
    ActionForbidden,
    ActionNotFound,
    execute_mock_purchase_order,
    get_automation_action,
    list_automation_actions,
    reconcile_mock_purchase_order,
)
from backend.app.db.session import get_db
from backend.app.identity.dependencies import (
    get_current_tenant_id,
    get_current_user,
    require_roles,
)
from backend.app.identity.service import get_user_roles
from backend.app.models import AutomationAction, User


router = APIRouter(prefix="/api/v1/automation", tags=["Automation"])


class MockPurchaseOrderExecute(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_id: UUID | None = None
    workflow_run_id: UUID | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=200)


def _action_response(action: AutomationAction) -> dict:
    return {
        "id": action.id,
        "tenant_id": action.tenant_id,
        "request_id": action.request_id,
        "decision_id": action.decision_id,
        "integration_id": action.integration_id,
        "action_type": action.action_type,
        "idempotency_key": action.idempotency_key,
        "status": action.status,
        "result": action.result,
    }


@router.post("/purchase-orders/{request_id}")
def execute_purchase_order(
    request_id: UUID,
    body: MockPurchaseOrderExecute,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    roles = set(get_user_roles(db, current_user.id, tenant_id))
    if "admin" not in roles:
        raise HTTPException(status_code=403, detail="Tenant admin role is required")
    try:
        action, created = execute_mock_purchase_order(
            db,
            tenant_id,
            request_id,
            current_user.id,
            actor_roles=roles,
            decision_id=body.decision_id,
            workflow_run_id=body.workflow_run_id,
            idempotency_key=body.idempotency_key,
        )
    except ActionNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ActionForbidden as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ActionConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    response = _action_response(action)
    response["created"] = created
    return response


@router.get("")
def get_actions(
    _: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    return [_action_response(action) for action in list_automation_actions(db, tenant_id)]


@router.get("/{action_id}")
def get_action(
    action_id: UUID,
    _: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    action = get_automation_action(db, tenant_id, action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="Automation action not found")
    return _action_response(action)


@router.post("/purchase-orders/{request_id}/reconcile")
def reconcile_purchase_order(
    request_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    roles = set(get_user_roles(db, current_user.id, tenant_id))
    if "admin" not in roles:
        raise HTTPException(status_code=403, detail="Tenant admin role is required")
    try:
        action = reconcile_mock_purchase_order(
            db,
            tenant_id,
            request_id,
            current_user.id,
            actor_roles=roles,
        )
    except ActionNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return _action_response(action)
