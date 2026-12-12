from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select, cast, Text
from sqlalchemy.orm import Session

from backend.app.db.session import get_db
from backend.app.audit.service import record_security_denial
from backend.app.identity.dependencies import get_current_tenant_id, get_current_user
from backend.app.identity.service import get_user_roles
from backend.app.models import (
    ApprovalTask, AutomationAction, BusinessRequest, Decision, LLMAnalysis, RequestEvent,
    MLModel, MLPrediction, User, WorkflowRun,
)


router = APIRouter(prefix="/api/v1/dashboard", tags=["Dashboard"])


def _request_summary(request: BusinessRequest, escalation_status: str | None = None) -> dict:
    payload = request.payload or {}
    return {
        "id": str(request.id),
        "request_type": request.request_type,
        "status": request.status,
        "escalation_status": escalation_status,
        "title": payload.get("title"),
        "amount": payload.get("amount"),
        "currency": payload.get("currency"),
        "vendor": payload.get("vendor"),
        "submitted_by": str(request.submitted_by),
        "created_at": request.created_at,
        "updated_at": request.updated_at,
    }


@router.get("/requests")
def dashboard_requests(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    status_value: str | None = Query(default=None, max_length=40),
    q: str | None = Query(default=None, min_length=1, max_length=100),
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    roles = set(get_user_roles(db, current_user.id, tenant_id))
    statement = select(BusinessRequest).where(BusinessRequest.tenant_id == tenant_id)
    if not roles.intersection({"admin", "approver", "decision_evaluator", "auditor"}):
        statement = statement.where(BusinessRequest.submitted_by == current_user.id)
    if status_value:
        statement = statement.where(BusinessRequest.status == status_value)
    if q:
        statement = statement.where(cast(BusinessRequest.payload, Text).ilike(f"%{q}%"))
    rows = db.scalars(statement.order_by(
        BusinessRequest.created_at.desc(), BusinessRequest.id.desc()
    ).offset(offset).limit(limit)).all()
    request_ids = [row.id for row in rows]
    escalation_events = db.scalars(select(RequestEvent).where(
        RequestEvent.tenant_id == tenant_id,
        RequestEvent.request_id.in_(request_ids),
        RequestEvent.event_type.in_(["complaint_escalated", "operational_issue_processed"]),
    )).all() if request_ids else []
    escalated_ids = {
        event.request_id for event in escalation_events
        if event.event_type == "complaint_escalated"
        or (event.event_data or {}).get("outcome") == "escalate"
    }
    return {
        "items": [_request_summary(row, "escalated" if row.id in escalated_ids else None) for row in rows],
        "limit": limit,
        "offset": offset,
    }


@router.get("/requests/{request_id}")
def dashboard_request_detail(
    request_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    request = db.scalar(select(BusinessRequest).where(
        BusinessRequest.tenant_id == tenant_id,
        BusinessRequest.id == request_id,
    ))
    if request is None:
        from fastapi import HTTPException
        record_security_denial(
            db, tenant_id=tenant_id, actor_user_id=current_user.id,
            resource_type="business_request", resource_id=request_id,
            action="dashboard_request_detail", reason_code="not_found_or_cross_tenant",
            source="dashboard_api",
        )
        raise HTTPException(status_code=404, detail="Request not found")
    roles = set(get_user_roles(db, current_user.id, tenant_id))
    if request.submitted_by != current_user.id and not roles.intersection(
        {"admin", "approver", "decision_evaluator", "auditor"}
    ):
        from fastapi import HTTPException
        record_security_denial(
            db, tenant_id=tenant_id, actor_user_id=current_user.id,
            resource_type="business_request", resource_id=request_id,
            related_request_id=request_id,
            action="dashboard_request_detail", reason_code="not_visible_to_actor",
            source="dashboard_api",
        )
        raise HTTPException(status_code=404, detail="Request not found")
    runs = db.scalars(select(WorkflowRun).where(
        WorkflowRun.tenant_id == tenant_id, WorkflowRun.request_id == request_id,
    ).order_by(WorkflowRun.started_at.desc())).all()
    decisions = db.scalars(select(Decision).where(
        Decision.tenant_id == tenant_id, Decision.request_id == request_id,
    ).order_by(Decision.decided_at.desc())).all()
    approvals = db.scalars(select(ApprovalTask).where(
        ApprovalTask.tenant_id == tenant_id, ApprovalTask.request_id == request_id,
    ).order_by(ApprovalTask.created_at.desc())).all()
    actions = db.scalars(select(AutomationAction).where(
        AutomationAction.tenant_id == tenant_id, AutomationAction.request_id == request_id,
    )).all()
    predictions = db.scalars(select(MLPrediction).where(
        MLPrediction.tenant_id == tenant_id, MLPrediction.request_id == request_id,
    )).all()
    analyses = db.scalars(select(LLMAnalysis).where(
        LLMAnalysis.tenant_id == tenant_id, LLMAnalysis.request_id == request_id,
    )).all()
    request_events = db.scalars(select(RequestEvent).where(
        RequestEvent.tenant_id == tenant_id,
        RequestEvent.request_id == request_id,
    ).order_by(RequestEvent.created_at.asc(), RequestEvent.id.asc())).all()
    escalation_status = "escalated" if any(
        event.event_type == "complaint_escalated"
        or (event.event_type == "operational_issue_processed" and (event.event_data or {}).get("outcome") == "escalate")
        for event in request_events
    ) else None
    return {
        "request": _request_summary(request, escalation_status),
        "events": [{
            "event_type": row.event_type,
            "created_at": row.created_at,
            "actor_user_id": str(row.actor_user_id) if row.actor_user_id else None,
            "previous_state": row.previous_state,
            "new_state": row.new_state,
            "data": row.event_data or {},
        } for row in request_events],
        "workflows": [{"id": str(row.id), "status": row.status, "current_step": row.current_step} for row in runs],
        "predictions": [{"id": str(row.id), "label": row.prediction, "confidence": row.confidence, "created_at": row.created_at} for row in predictions],
        "analyses": [{
            "id": str(row.id),
            "risk_level": (row.result_json or {}).get("risk_level"),
            "policy_alignment": (row.result_json or {}).get("policy_alignment"),
            "requires_human_review": (row.result_json or {}).get("requires_human_review"),
            "provider": row.provider_name,
            "model": row.model_name,
            "created_at": row.created_at,
        } for row in analyses],
        "decisions": [{"id": str(row.id), "outcome": row.outcome, "authorization_status": row.authorization_status, "policy_version": row.policy_version, "decided_at": row.decided_at} for row in decisions],
        "approvals": [{"id": str(row.id), "status": row.status, "due_date": row.due_date, "resolved_at": row.resolved_at} for row in approvals],
        "automation": [{
            "id": str(row.id), "status": row.status,
            "purchase_order_id": (row.result or {}).get("purchase_order_id"),
            "live_external_action": (row.result or {}).get("live_external_action", False),
        } for row in actions],
    }


@router.get("/summary")
def dashboard_summary(
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    roles = set(get_user_roles(db, current_user.id, tenant_id))
    statement = select(BusinessRequest.status, func.count()).where(
        BusinessRequest.tenant_id == tenant_id
    ).group_by(BusinessRequest.status)
    if not roles.intersection({"admin", "approver", "decision_evaluator", "auditor"}):
        statement = statement.where(BusinessRequest.submitted_by == current_user.id)
    counts = {status: count for status, count in db.execute(statement).all()}
    if roles.intersection({"admin", "approver", "decision_evaluator", "auditor"}):
        workflow_total = db.scalar(select(func.count()).select_from(WorkflowRun).where(
            WorkflowRun.tenant_id == tenant_id,
        )) or 0
        workflow_ready = db.scalar(select(func.count()).select_from(WorkflowRun).where(
            WorkflowRun.tenant_id == tenant_id,
            WorkflowRun.status == "ready_for_decision",
        )) or 0
        counts["workflows_ready_for_decision"] = workflow_ready
        counts["workflow_handoff_completion_rate"] = (
            round(workflow_ready / workflow_total, 4) if workflow_total else 0.0
        )
        counts["pending_approvals"] = db.scalar(select(func.count()).select_from(ApprovalTask).where(
            ApprovalTask.tenant_id == tenant_id,
            ApprovalTask.status.in_(["pending", "assigned", "escalated"]),
        ))
        counts["workflows_ready_or_failed"] = db.scalar(select(func.count()).select_from(WorkflowRun).where(
            WorkflowRun.tenant_id == tenant_id,
            WorkflowRun.status.in_(["ready_for_decision", "review_required", "failed"]),
        ))
        counts["automation_failed_or_uncertain"] = db.scalar(select(func.count()).select_from(AutomationAction).where(
            AutomationAction.tenant_id == tenant_id,
            AutomationAction.status.in_(["failed", "uncertain"]),
        ))
    return counts
