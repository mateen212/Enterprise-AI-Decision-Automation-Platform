import logging
from datetime import datetime
from uuid import UUID

from sqlalchemy import event, or_, select
from sqlalchemy.orm import Session

from backend.app.audit.context import current_correlation_id
from backend.app.models import (
    ApprovalTask,
    AuditLog,
    AutomationAction,
    BusinessRequest,
    Decision,
    LLMAnalysis,
    MLPrediction,
    RequestEvent,
    WorkflowEvent,
    WorkflowRun,
)


_ALLOWED_METADATA_KEYS = {
    "action", "action_type", "attempt", "correlation_id", "decision_id", "event",
    "failure_code", "from_state", "model_id", "model_version", "outcome",
    "policy_id", "policy_version", "previous_state", "purchase_order_id",
    "reason", "reason_code", "request_id", "resource_type", "result",
    "schema_version", "status", "step", "escalation_status", "http_status",
    "task_type", "to_state", "workflow_id", "workflow_version",
        "row_count", "train_count", "validation_count", "test_count",
        "snapshot_hash", "report_id", "observed_count", "model_version",
        "previous_model_id",
}


def redact_metadata(value, *, depth: int = 0):
    if depth > 5:
        return "[redacted]"
    if isinstance(value, dict):
        return {
            str(key): redact_metadata(item, depth=depth + 1)
            for key, item in value.items()
            if str(key).lower() in _ALLOWED_METADATA_KEYS
        }
    if isinstance(value, list):
        return [redact_metadata(item, depth=depth + 1) for item in value[:50]]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value if not isinstance(value, str) or len(value) <= 500 else value[:500]
    return str(value)[:200]


def append_audit_event(
    db: Session,
    *,
    tenant_id: UUID,
    actor_user_id: UUID | None,
    entity_type: str,
    entity_id: UUID,
    event_type: str,
    source: str,
    metadata: dict | None = None,
    request_id: UUID | None = None,
    workflow_run_id: UUID | None = None,
    decision_id: UUID | None = None,
    approval_id: UUID | None = None,
    automation_action_id: UUID | None = None,
    outcome: str | None = None,
    correlation_id: str | None = None,
) -> AuditLog:
    record = AuditLog(
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        action=event_type,
        event_type=event_type,
        source=source,
        schema_version=1,
        metadata_json=redact_metadata(metadata or {}),
        request_id=request_id,
        workflow_run_id=workflow_run_id,
        decision_id=decision_id,
        approval_id=approval_id,
        automation_action_id=automation_action_id,
        outcome=outcome,
        correlation_id=correlation_id or current_correlation_id(),
    )
    db.add(record)
    return record


def record_security_denial(
    db: Session,
    *,
    tenant_id: UUID,
    actor_user_id: UUID,
    resource_type: str,
    resource_id: UUID,
    related_request_id: UUID | None = None,
    action: str,
    reason_code: str,
    source: str,
) -> AuditLog | None:
    """Best-effort, tenant-scoped audit of a denied API operation.

    Only the authenticated actor's tenant is recorded. The supplied opaque
    resource UUID is stored as the audit entity ID; no resource data or
    owning tenant is queried or copied into the event.
    """
    correlation_id = current_correlation_id()
    try:
        record = append_audit_event(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            entity_type="security_attempt",
            entity_id=resource_id,
            event_type="security_operation_denied",
            source=source,
            metadata={
                "action": action,
                "resource_type": resource_type,
                "reason_code": reason_code,
                "http_status": 403 if reason_code == "forbidden" else 404,
            },
            request_id=related_request_id,
            outcome="denied",
            correlation_id=correlation_id,
        )
        db.commit()
        return record
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        logging.getLogger(__name__).exception(
            "Could not persist a security denial audit event"
        )
        return None


def list_audit_events(
    db: Session,
    tenant_id: UUID,
    *,
    limit: int,
    offset: int,
    request_id: UUID | None = None,
    actor_id: UUID | None = None,
    event_type: str | None = None,
    workflow_id: UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
):
    statement = select(AuditLog).where(AuditLog.tenant_id == tenant_id)
    if request_id is not None:
        statement = statement.where(AuditLog.request_id == request_id)
    if actor_id is not None:
        statement = statement.where(AuditLog.actor_user_id == actor_id)
    if event_type is not None:
        statement = statement.where(AuditLog.event_type == event_type)
    if workflow_id is not None:
        statement = statement.where(AuditLog.workflow_run_id == workflow_id)
    if since is not None:
        statement = statement.where(AuditLog.created_at >= since)
    if until is not None:
        statement = statement.where(AuditLog.created_at <= until)
    return list(db.scalars(
        statement.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset(offset).limit(limit)
    ).all())


def _audit_item(row: AuditLog) -> dict:
    return {
        "id": str(row.id),
        "tenant_id": str(row.tenant_id),
        "actor_user_id": str(row.actor_user_id) if row.actor_user_id else None,
        "event_type": row.action if row.event_type in {None, "legacy"} else row.event_type,
        "entity_type": row.entity_type,
        "entity_id": str(row.entity_id),
        "request_id": str(row.request_id) if row.request_id else None,
        "workflow_run_id": str(row.workflow_run_id) if row.workflow_run_id else None,
        "decision_id": str(row.decision_id) if row.decision_id else None,
        "approval_id": str(row.approval_id) if row.approval_id else None,
        "automation_action_id": (
            str(row.automation_action_id) if row.automation_action_id else None
        ),
        "correlation_id": row.correlation_id,
        "timestamp": row.created_at,
        "outcome": row.outcome,
        "metadata": redact_metadata(row.metadata_json or {}),
        "source": row.source or "legacy",
        "schema_version": row.schema_version or 1,
    }


def request_timeline(db: Session, tenant_id: UUID, request_id: UUID) -> list[dict]:
    request = db.scalar(select(BusinessRequest).where(
        BusinessRequest.tenant_id == tenant_id,
        BusinessRequest.id == request_id,
    ))
    if request is None:
        return []
    runs = list(db.scalars(select(WorkflowRun).where(
        WorkflowRun.tenant_id == tenant_id,
        WorkflowRun.request_id == request_id,
    )).all())
    run_ids = [run.id for run in runs]
    decisions = list(db.scalars(select(Decision).where(
        Decision.tenant_id == tenant_id,
        Decision.request_id == request_id,
    )).all())
    decision_ids = [decision.id for decision in decisions]
    approvals = list(db.scalars(select(ApprovalTask).where(
        ApprovalTask.tenant_id == tenant_id,
        ApprovalTask.request_id == request_id,
    )).all())
    approval_ids = [approval.id for approval in approvals]
    actions = list(db.scalars(select(AutomationAction).where(
        AutomationAction.tenant_id == tenant_id,
        AutomationAction.request_id == request_id,
    )).all())
    action_ids = [action.id for action in actions]

    items = []
    items.extend({
        "event_type": event.event_type,
        "timestamp": event.created_at,
        "actor_user_id": str(event.actor_user_id) if event.actor_user_id else None,
        "source": "request_event",
        "entity_id": str(event.id),
        "state": {"from": event.previous_state, "to": event.new_state},
        "metadata": redact_metadata(event.event_data or {}),
    } for event in db.scalars(select(RequestEvent).where(
        RequestEvent.tenant_id == tenant_id,
        RequestEvent.request_id == request_id,
    )).all())

    if run_ids:
        items.extend({
            "event_type": event.event_type,
            "timestamp": event.created_at,
            "actor_user_id": str(event.actor_user_id) if event.actor_user_id else None,
            "source": "workflow_event",
            "entity_id": str(event.id),
            "workflow_run_id": str(event.workflow_run_id),
            "state": {"from": event.from_state, "to": event.to_state},
            "metadata": redact_metadata(event.event_data or {}),
        } for event in db.scalars(select(WorkflowEvent).where(
            WorkflowEvent.tenant_id == tenant_id,
            WorkflowEvent.workflow_run_id.in_(run_ids),
        )).all())

    for kind, rows, stamp in (
        ("decision", decisions, "decided_at"),
        ("approval", approvals, "created_at"),
        ("automation", actions, "created_at"),
    ):
        for row in rows:
            at = getattr(row, stamp, None)
            if at is None:
                continue
            item = {
                "event_type": f"{kind}_{getattr(row, 'outcome', getattr(row, 'status', 'recorded'))}",
                "timestamp": at,
                "actor_user_id": str(getattr(row, "decision_actor_id", None))
                if getattr(row, "decision_actor_id", None) else None,
                "source": kind,
                "entity_id": str(row.id),
                "state": getattr(row, "status", getattr(row, "outcome", None)),
                "metadata": {},
            }
            if kind == "decision":
                item["state"] = row.outcome
                item["metadata"] = redact_metadata({
                    "policy_version": row.policy_version,
                    "reason": row.explanation,
                })
            items.append(item)
            if kind == "approval" and row.resolved_at:
                items.append({
                    **item,
                    "event_type": f"approval_{row.status}",
                    "timestamp": row.resolved_at,
                    "actor_user_id": str(row.decision_actor_id) if row.decision_actor_id else None,
                })
    entity_ids = [request_id, *run_ids, *decision_ids, *approval_ids, *action_ids]
    audit_rows = db.scalars(select(AuditLog).where(
        AuditLog.tenant_id == tenant_id,
        or_(
            AuditLog.request_id == request_id,
            AuditLog.entity_id.in_(entity_ids),
        ),
    )).all()
    items.extend({**_audit_item(row), "source": row.source or "audit_log"} for row in audit_rows)

    items.extend({
        "event_type": "ml_prediction_created",
        "timestamp": row.created_at,
        "actor_user_id": None,
        "source": "ml_prediction",
        "entity_id": str(row.id),
        "workflow_run_id": str(row.workflow_run_id) if row.workflow_run_id else None,
        "state": row.prediction,
        "metadata": {"model_id": str(row.model_id), "confidence": row.confidence},
    } for row in db.scalars(select(MLPrediction).where(
        MLPrediction.tenant_id == tenant_id,
        MLPrediction.request_id == request_id,
    )).all())
    items.extend({
        "event_type": "llm_analysis_created",
        "timestamp": row.created_at,
        "actor_user_id": None,
        "source": "llm_analysis",
        "entity_id": str(row.id),
        "workflow_run_id": str(row.workflow_run_id) if row.workflow_run_id else None,
        "state": "completed",
        "metadata": {"provider": row.provider_name, "model": row.model_name},
    } for row in db.scalars(select(LLMAnalysis).where(
        LLMAnalysis.tenant_id == tenant_id,
        LLMAnalysis.request_id == request_id,
    )).all())
    return sorted(items, key=lambda item: (item["timestamp"], item.get("entity_id", "")))


@event.listens_for(AuditLog, "before_update")
def _deny_audit_update(mapper, connection, target):
    raise ValueError("Audit records are append-only")


@event.listens_for(AuditLog, "before_delete")
def _deny_audit_delete(mapper, connection, target):
    raise ValueError("Audit records are append-only")


@event.listens_for(AuditLog, "before_insert")
def _normalize_legacy_audit_insert(mapper, connection, target):
    if not target.event_type or target.event_type == "legacy":
        target.event_type = target.action
    if not target.source or target.source == "legacy":
        target.source = "legacy_application"
