from datetime import datetime, timezone
import re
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
    Policy,
    RequestEvent,
    Tenant,
    User,
    WorkflowRun,
)
from backend.app.decisions.service import (
    DecisionForbidden,
    decision_prediction_evidence_valid,
    revalidate_decision_policy,
)
from backend.app.decisions.payload import canonical_decision_payload
from backend.app.identity.service import get_user_roles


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


def _payload_hash(request: BusinessRequest, decision: Decision) -> str:
    return canonical_decision_payload(request.payload)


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
    workflow_run_id: UUID | None = None,
) -> tuple[BusinessRequest, Decision]:
    tenant = db.scalar(
        select(Tenant).where(
            Tenant.id == tenant_id,
            Tenant.status == "active",
        ).with_for_update()
    )
    if tenant is None:
        raise ActionForbidden("Tenant is inactive")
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
    if request.status != "approved":
        raise ActionForbidden("Request is not approved")
    current_payload_hash = canonical_decision_payload(request.payload)

    statement = select(Decision).where(
        Decision.tenant_id == tenant_id,
        Decision.request_id == request_id,
    )
    if decision_id is not None:
        statement = statement.where(Decision.id == decision_id)
    decision = db.scalar(statement.order_by(Decision.decided_at.desc()))
    if decision is None:
        raise ActionForbidden("An authoritative Module 8 decision is required")
    if decision.authorization_status != "authoritative":
        raise ActionForbidden("The decision was revoked or superseded")
    if decision.workflow_run_id is None:
        raise ActionForbidden("The decision is not bound to a workflow run")
    if not isinstance(decision.payload_hash, str) or re.fullmatch(
        r"[0-9a-f]{64}", decision.payload_hash
    ) is None:
        raise ActionForbidden("Decision payload is not bound")
    if decision.payload_hash != current_payload_hash:
        raise ActionForbidden("Request payload changed after decision")
    if workflow_run_id is not None and decision.workflow_run_id != workflow_run_id:
        raise ActionForbidden("Decision belongs to a different workflow run")
    run = db.scalar(
        select(WorkflowRun).where(
            WorkflowRun.tenant_id == tenant_id,
            WorkflowRun.id == decision.workflow_run_id,
            WorkflowRun.request_id == request_id,
        )
    )
    if run is None:
        raise ActionForbidden("The decision workflow run is unavailable")
    if run.status not in {"ready_for_decision", "completed"}:
        raise ActionForbidden("The workflow is not decision-ready")
    try:
        revalidate_decision_policy(
            db,
            tenant_id,
            "purchase_request",
            decision,
        )
    except DecisionForbidden as error:
        raise ActionForbidden(str(error)) from error
    if not decision_prediction_evidence_valid(
        db, tenant_id, request, decision.workflow_run_id
    ):
        raise ActionForbidden("Prediction evidence is missing, stale, or unverified")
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
    if approval.resolved_at is None:
        raise ActionForbidden("The human approval resolution is incomplete")
    if not isinstance(approval.payload_hash, str) or re.fullmatch(
        r"[0-9a-f]{64}", approval.payload_hash
    ) is None:
        raise ActionForbidden("Approval payload is not bound")
    if approval.payload_hash != decision.payload_hash:
        raise ActionForbidden("Approval payload does not match decision")
    if approval.decision_actor_id is None:
        raise ActionForbidden("The human approval actor is unavailable")
    actor = db.scalar(
        select(User).where(
            User.tenant_id == tenant_id,
            User.id == approval.decision_actor_id,
            User.status == "active",
        )
    )
    tenant = db.scalar(
        select(Tenant).where(
            Tenant.id == tenant_id,
            Tenant.status == "active",
        )
    )
    if actor is None or tenant is None:
        raise ActionForbidden("The human approval actor or tenant is inactive")
    required_roles = decision.policy_snapshot.get("rules", {}).get(
        "approval_roles"
    )
    if not isinstance(required_roles, list) or not required_roles:
        raise ActionForbidden("The decision has no valid approval-role policy")
    current_roles = set(
        get_user_roles(db, actor.id, tenant_id)
    )
    if not current_roles.intersection(set(required_roles)):
        raise ActionForbidden(
            "The human approval actor no longer satisfies the configured roles"
        )
    if approval.due_date is not None:
        due = approval.due_date
        if due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        if due <= datetime.now(timezone.utc):
            raise ActionForbidden("The human approval is expired")
    return request, decision


def execute_mock_purchase_order(
    db: Session,
    tenant_id: UUID,
    request_id: UUID,
    actor_user_id: UUID,
    *,
    decision_id: UUID | None = None,
    workflow_run_id: UUID | None = None,
    idempotency_key: str | None = None,
    adapter: MockPurchaseOrderAdapter | None = None,
    actor_roles: set[str] | None = None,
) -> tuple[AutomationAction, bool]:
    caller = db.scalar(
        select(User).where(
            User.tenant_id == tenant_id,
            User.id == actor_user_id,
            User.status == "active",
        )
    )
    tenant = db.scalar(
        select(Tenant).where(
            Tenant.id == tenant_id,
            Tenant.status == "active",
        )
    )
    if caller is None or tenant is None:
        raise ActionForbidden("Caller or tenant is inactive")
    actor_roles = set(get_user_roles(db, actor_user_id, tenant_id))
    if "admin" not in actor_roles:
        raise ActionForbidden("Tenant admin role is required")
    request, decision = _authorized_decision(
        db,
        tenant_id,
        request_id,
        decision_id=decision_id,
        workflow_run_id=workflow_run_id,
    )
    payload_hash = _payload_hash(request, decision)
    if idempotency_key is None:
        idempotency_key = f"mock-po:{tenant_id}:{request_id}:{decision.id}"
    if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 200:
        raise ActionConflict("Idempotency key must be 1-200 characters")
    existing = db.scalar(
        select(AutomationAction)
        .where(
            AutomationAction.tenant_id == tenant_id,
            AutomationAction.idempotency_key == idempotency_key,
        )
        .with_for_update()
    )
    if existing is not None:
        if (
            existing.request_id != request_id
            or existing.action_type != ACTION_TYPE
            or existing.decision_id != decision.id
            or existing.payload_hash not in {None, payload_hash}
        ):
            raise ActionConflict(
                "Idempotency key was reused with different action data"
            )
        if existing.payload_hash is None or re.fullmatch(
            r"[0-9a-f]{64}", existing.payload_hash
        ) is None:
            raise ActionConflict("Existing action has no valid payload binding")
        return existing, False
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
        if (
            existing.idempotency_key != idempotency_key
            or existing.decision_id != decision.id
            or existing.payload_hash not in {None, payload_hash}
        ):
            raise ActionConflict(
                "This request/action was already created with a different idempotency key"
            )
        if not isinstance(existing.payload_hash, str) or re.fullmatch(
            r"[0-9a-f]{64}", existing.payload_hash
        ) is None:
            raise ActionConflict("Existing action has no valid payload binding")
        return existing, False

    approval_task_id = None
    if decision.outcome in {"requires_human_review", "held"}:
        approval = db.scalar(
            select(ApprovalTask).where(
                ApprovalTask.tenant_id == tenant_id,
                ApprovalTask.request_id == request_id,
                ApprovalTask.decision_id == decision.id,
                ApprovalTask.status == "approved",
            )
        )
        if approval is not None:
            approval_task_id = approval.id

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
        workflow_run_id=decision.workflow_run_id,
        policy_id=decision.policy_id,
        policy_version=decision.policy_version,
        approval_task_id=approval_task_id,
        payload_hash=payload_hash,
        authorization_snapshot={
            "tenant_id": str(tenant_id),
            "request_id": str(request_id),
            "workflow_run_id": str(decision.workflow_run_id),
            "decision_id": str(decision.id),
            "policy_id": str(decision.policy_id) if decision.policy_id else None,
            "policy_version": decision.policy_version,
            "approval_task_id": str(approval_task_id) if approval_task_id else None,
            "action_type": ACTION_TYPE,
            "payload_hash": payload_hash,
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
    actor_roles: set[str] | None = None,
) -> AutomationAction:
    caller = db.scalar(
        select(User).where(
            User.tenant_id == tenant_id,
            User.id == actor_user_id,
            User.status == "active",
        )
    )
    tenant = db.scalar(
        select(Tenant).where(
            Tenant.id == tenant_id,
            Tenant.status == "active",
        )
    )
    if caller is None or tenant is None:
        raise ActionForbidden("Caller or tenant is inactive")
    actor_roles = set(get_user_roles(db, actor_user_id, tenant_id))
    if "admin" not in actor_roles:
        raise ActionForbidden("Tenant admin role is required")
    locked_tenant = db.scalar(
        select(Tenant).where(
            Tenant.id == tenant_id,
            Tenant.status == "active",
        ).with_for_update()
    )
    if locked_tenant is None:
        raise ActionForbidden("Caller or tenant is inactive")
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

    original_result = dict(action.result or {})
    try:
        request, decision = _authorized_decision(
            db,
            tenant_id,
            request_id,
            decision_id=action.decision_id,
            workflow_run_id=action.workflow_run_id,
        )
        current_payload_hash = canonical_decision_payload(request.payload)
        if not isinstance(action.payload_hash, str) or re.fullmatch(
            r"[0-9a-f]{64}", action.payload_hash
        ) is None:
            raise ActionForbidden("Automation action payload is not bound")
        if action.payload_hash != current_payload_hash:
            raise ActionForbidden("Request payload changed before reconciliation")
        result = MockPurchaseOrderAdapter().create(tenant_id, request)
    except (ActionNotFound, ActionForbidden, Exception):
        action.result = {
            **(action.result or {}),
            "history": [
                *(action.result or {}).get("history", []),
                {
                    "event": "reconciliation_failed",
                    "original_result": original_result,
                    "at": _utcnow().isoformat(),
                },
            ],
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
