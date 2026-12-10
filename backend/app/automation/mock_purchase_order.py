from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.models import (
    ApprovalTask,
    AuditLog,
    AutomationAction,
    BusinessRequest,
    Decision,
    RequestEvent,
)


ACTION_TYPE = "mock_create_purchase_order"


class ActionNotFound(LookupError):
    pass


class ActionForbidden(PermissionError):
    pass


class ActionConflict(ValueError):
    pass


class MockPurchaseOrderAdapter:
    name = "mock_purchase_order"

    def create(self, tenant_id: UUID, request: BusinessRequest) -> dict:
        amount = request.payload.get("amount")
        vendor = str(request.payload.get("vendor", "unassigned"))[:200]
        return {
            "adapter": self.name,
            "provider": "mock",
            "purchase_order_id": f"MOCK-PO-{uuid4().hex[:16].upper()}",
            "tenant_id": str(tenant_id),
            "request_id": str(request.id),
            "amount": amount,
            "currency": str(request.payload.get("currency", "USD"))[:3],
            "vendor": vendor,
            "executed_at": datetime.now(timezone.utc).isoformat(),
            "live_external_action": False,
        }


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _audit(
    db: Session,
    tenant_id: UUID,
    actor_user_id: UUID,
    action_id: UUID,
    action: str,
    metadata: dict,
) -> None:
    db.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            entity_type="automation_action",
            entity_id=action_id,
            action=action,
            metadata_json=metadata,
        )
    )


def _authorized_decision(
    db: Session,
    tenant_id: UUID,
    request_id: UUID,
    *,
    decision_id: UUID | None = None,
) -> tuple[BusinessRequest, Decision]:
    request = db.scalar(
        select(BusinessRequest)
        .where(
            BusinessRequest.tenant_id == tenant_id,
            BusinessRequest.id == request_id,
        )
        .with_for_update()
    )
    if request is None:
        raise ActionNotFound("Business request not found")
    if request.request_type != "purchase_request":
        raise ActionForbidden("Only purchase requests may create mock purchase orders")

    statement = select(Decision).where(
        Decision.tenant_id == tenant_id,
        Decision.request_id == request_id,
    )
    if decision_id is not None:
        statement = statement.where(Decision.id == decision_id)
    decision = db.scalar(statement.order_by(Decision.decided_at.desc()))
    if decision is None:
        raise ActionForbidden("An authoritative Module 8 decision is required")
    if decision.outcome == "approved":
        return request, decision
    if decision.outcome not in {"requires_human_review", "held"}:
        raise ActionForbidden("The purchase request was not approved")

    approval = db.scalar(
        select(ApprovalTask).where(
            ApprovalTask.tenant_id == tenant_id,
            ApprovalTask.request_id == request_id,
            ApprovalTask.decision_id == decision.id,
            ApprovalTask.status == "approved",
        )
    )
    if approval is None:
        raise ActionForbidden("The purchase has not been approved by a human approver")
    return request, decision


def execute_mock_purchase_order(
    db: Session,
    tenant_id: UUID,
    request_id: UUID,
    actor_user_id: UUID,
    *,
    decision_id: UUID | None = None,
    adapter: MockPurchaseOrderAdapter | None = None,
) -> tuple[AutomationAction, bool]:
    request, decision = _authorized_decision(
        db,
        tenant_id,
        request_id,
        decision_id=decision_id,
    )

    idempotency_key = f"mock-po:{tenant_id}:{request_id}:{decision.id}"
    existing = db.scalar(
        select(AutomationAction)
        .where(
            AutomationAction.tenant_id == tenant_id,
            AutomationAction.request_id == request_id,
            AutomationAction.action_type == ACTION_TYPE,
        )
        .with_for_update()
    )
    if existing is not None:
        return existing, False

    action = AutomationAction(
        tenant_id=tenant_id,
        request_id=request_id,
        decision_id=decision.id,
        integration_id=None,
        action_type=ACTION_TYPE,
        idempotency_key=idempotency_key,
        status="pending",
        result={
            "provider": "mock",
            "live_external_action": False,
        },
    )
    db.add(action)
    db.flush()
    try:
        result = (adapter or MockPurchaseOrderAdapter()).create(tenant_id, request)
    except Exception:
        action.status = "failed"
        action.result = {
            "provider": "mock",
            "live_external_action": False,
            "error": "Mock adapter execution failed",
        }
        db.add(
            RequestEvent(
                tenant_id=tenant_id,
                request_id=request.id,
                actor_user_id=actor_user_id,
                event_type="automation_failed",
                event_data={"action_type": ACTION_TYPE},
                previous_state=request.status,
                new_state=request.status,
            )
        )
        _audit(
            db,
            tenant_id,
            actor_user_id,
            action.id,
            "automation_failed",
            {"action_type": ACTION_TYPE},
        )
        db.commit()
        db.refresh(action)
        return action, True

    action.status = "completed"
    action.result = result
    db.add(
        RequestEvent(
            tenant_id=tenant_id,
            request_id=request.id,
            actor_user_id=actor_user_id,
            event_type="automation_completed",
            event_data={
                "action_type": ACTION_TYPE,
                "purchase_order_id": result["purchase_order_id"],
            },
            previous_state=request.status,
            new_state=request.status,
        )
    )
    _audit(
        db,
        tenant_id,
        actor_user_id,
        action.id,
        "automation_completed",
        {
            "action_type": ACTION_TYPE,
            "purchase_order_id": result["purchase_order_id"],
            "decision_id": str(decision.id),
        },
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(AutomationAction).where(
                AutomationAction.tenant_id == tenant_id,
                AutomationAction.request_id == request_id,
                AutomationAction.action_type == ACTION_TYPE,
            )
        )
        if existing is None:
            raise
        return existing, False
    db.refresh(action)
    return action, True


def reconcile_mock_purchase_order(
    db: Session,
    tenant_id: UUID,
    request_id: UUID,
    actor_user_id: UUID,
) -> AutomationAction:
    action = db.scalar(
        select(AutomationAction)
        .where(
            AutomationAction.tenant_id == tenant_id,
            AutomationAction.request_id == request_id,
            AutomationAction.action_type == ACTION_TYPE,
        )
        .with_for_update()
    )
    if action is None:
        raise ActionNotFound("Automation action not found")
    if action.status != "failed":
        return action

    try:
        request, decision = _authorized_decision(
            db,
            tenant_id,
            request_id,
            decision_id=action.decision_id,
        )
        result = MockPurchaseOrderAdapter().create(tenant_id, request)
    except (ActionNotFound, ActionForbidden, Exception):
        action.result = {
            **(action.result or {}),
            "reconciliation_error": "Authorization or mock adapter unavailable",
        }
        _audit(
            db,
            tenant_id,
            actor_user_id,
            action.id,
            "automation_reconciliation_failed",
            {"action_type": ACTION_TYPE},
        )
        db.commit()
        db.refresh(action)
        return action

    action.status = "completed"
    action.result = result
    _audit(
        db,
        tenant_id,
        actor_user_id,
        action.id,
        "automation_reconciled",
        {
            "action_type": ACTION_TYPE,
            "purchase_order_id": result["purchase_order_id"],
            "decision_id": str(decision.id),
        },
    )
    db.commit()
    db.refresh(action)
    return action


def get_automation_action(
    db: Session,
    tenant_id: UUID,
    action_id: UUID,
) -> AutomationAction | None:
    return db.scalar(
        select(AutomationAction).where(
            AutomationAction.tenant_id == tenant_id,
            AutomationAction.id == action_id,
        )
    )


def list_automation_actions(
    db: Session,
    tenant_id: UUID,
) -> list[AutomationAction]:
    return list(
        db.scalars(
            select(AutomationAction)
            .where(AutomationAction.tenant_id == tenant_id)
            .order_by(AutomationAction.request_id)
        ).all()
    )
