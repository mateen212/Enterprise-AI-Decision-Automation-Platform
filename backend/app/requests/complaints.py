from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.audit.service import append_audit_event
from backend.app.identity.service import get_user_roles
from backend.app.knowledge.service import (
    EmbeddingUnavailable,
    KnowledgeSearchUnavailable,
    retrieve_chunks,
)
from backend.app.decisions.service import DecisionConflict, evaluate_complaint_policy
from backend.app.models import BusinessRequest, RequestEvent, Tenant, User


class ComplaintError(ValueError):
    pass


class ComplaintForbidden(PermissionError):
    pass


def _context(db: Session, tenant_id: UUID, actor_id: UUID, request_id: UUID):
    tenant = db.scalar(select(Tenant).where(Tenant.id == tenant_id, Tenant.status == "active"))
    actor = db.scalar(select(User).where(
        User.id == actor_id, User.tenant_id == tenant_id, User.status == "active"
    ))
    request = db.scalar(select(BusinessRequest).where(
        BusinessRequest.id == request_id,
        BusinessRequest.tenant_id == tenant_id,
        BusinessRequest.request_type == "customer_complaint",
    ))
    if tenant is None or actor is None or request is None:
        raise LookupError("Complaint not found")
    return actor, request, get_user_roles(db, actor.id, tenant_id)


def _event(db, tenant_id, request_id, actor_id, event_type, data, previous_state=None):
    request = db.get(BusinessRequest, request_id)
    db.add(RequestEvent(
        id=uuid4(), tenant_id=tenant_id, request_id=request_id,
        actor_user_id=actor_id, event_type=event_type, event_data=data,
        previous_state=previous_state if previous_state is not None else (request.status if request else None),
        new_state=data.get("status"),
    ))
    append_audit_event(
        db, tenant_id=tenant_id, actor_user_id=actor_id,
        entity_type="business_request", entity_id=request_id,
        event_type=event_type, source="complaint_workflow", request_id=request_id,
        metadata={
            "status": data.get("status"),
            "outcome": data.get("outcome") or data.get("action"),
            "action": data.get("action"),
            "escalation_status": data.get("escalation_status"),
            "policy_id": data.get("policy_id"),
            "policy_version": data.get("policy_version"),
        },
        outcome=data.get("outcome") or data.get("action"),
    )


def process_complaint(db: Session, tenant_id: UUID, actor_id: UUID, request_id: UUID):
    actor, request, roles = _context(db, tenant_id, actor_id, request_id)
    if not set(roles).intersection({"admin", "decision_evaluator"}):
        raise ComplaintForbidden("Complaint processing requires an evaluator")
    if request.status not in {"submitted", "in_review"}:
        raise ComplaintError("Complaint is not processable in its current state")
    description = request.payload["description"].lower()
    critical_terms = ("injury", "unsafe", "safety", "threat", "fraud")
    high_terms = ("damaged", "broken", "charged twice", "urgent", "unusable")
    priority = "critical" if any(term in description for term in critical_terms) else (
        "high" if any(term in description for term in high_terms) else "normal"
    )
    category = next((name for name, terms in {
        "product_quality": ("damaged", "broken", "defect"),
        "billing": ("charged", "invoice", "billing"),
        "delivery": ("delivery", "late", "shipment"),
    }.items() if any(term in description for term in terms)), "service")
    evidence = []
    retrieval_status = "no_tenant_evidence"
    retrieval_error = None
    try:
        evidence = retrieve_chunks(db, tenant_id, request.payload["description"], limit=3)
        retrieval_status = "retrieved" if evidence else "no_tenant_evidence"
    except (EmbeddingUnavailable, KnowledgeSearchUnavailable) as error:
        retrieval_status = "unavailable"
        retrieval_error = str(error)
    try:
        policy_evaluation = evaluate_complaint_policy(db, tenant_id, {
            "classification": category,
            "priority": priority,
            "category_details": request.payload["category_details"],
        })
    except DecisionConflict as error:
        raise ComplaintError(str(error)) from error
    previous_processing = db.scalar(select(RequestEvent).where(
        RequestEvent.tenant_id == tenant_id,
        RequestEvent.request_id == request.id,
        RequestEvent.event_type == "complaint_processed",
    ).order_by(RequestEvent.created_at.desc(), RequestEvent.id.desc()).limit(1))
    if request.status == "in_review" and previous_processing:
        prior = (previous_processing.event_data or {}).get("policy_evaluation") or {}
        if (prior.get("policy_id"), prior.get("policy_version")) == (
            policy_evaluation["policy_id"], policy_evaluation["policy_version"]
        ):
            raise ComplaintError("Complaint was already processed under the active policy")
    prior_escalation = db.scalar(select(RequestEvent.id).where(
        RequestEvent.tenant_id == tenant_id,
        RequestEvent.request_id == request.id,
        RequestEvent.event_type == "complaint_escalated",
    ).limit(1))
    outcome = policy_evaluation["outcome"]
    recommendation = "escalate_for_human_review" if outcome == "escalate" else outcome
    result = {
        "classification": category,
        "priority": priority,
        "recommendation": recommendation,
        "decision": outcome,
        "requires_human_review": policy_evaluation["requires_human_review"],
        "policy_status": "evaluated",
        "policy_id": policy_evaluation["policy_id"],
        "policy_version": policy_evaluation["policy_version"],
        "policy_evaluation": policy_evaluation,
        "explanation": policy_evaluation["explanation"],
        "knowledge_status": retrieval_status,
        "knowledge_error": retrieval_error,
        "escalation_status": "escalated" if prior_escalation else None,
        "evidence": [{"document_id": str(item["document_id"]), "chunk_id": str(item["chunk_id"]), "title": item["title"], "version": item["version"]} for item in evidence],
        "processed_at": datetime.now(timezone.utc).isoformat(),
    }
    previous_state = request.status
    request.status = "rejected" if outcome == "reject" else "in_review"
    result["status"] = request.status
    _event(db, tenant_id, request_id, actor.id, "complaint_processed", {"status": request.status, **result}, previous_state)
    db.commit()
    return result


def review_complaint(db: Session, tenant_id: UUID, actor_id: UUID, request_id: UUID, outcome: str, comment: str):
    actor, request, roles = _context(db, tenant_id, actor_id, request_id)
    evaluation = _current_policy_evaluation(db, tenant_id, request)
    if not set(roles).intersection(evaluation["required_reviewer_roles"]) or actor.id == request.submitted_by:
        raise ComplaintForbidden("A non-owner with a policy-required reviewer role is required")
    if outcome not in {"approve", "reject", "request_information"}:
        raise ComplaintError("Unsupported review outcome")
    if request.status != "in_review":
        raise ComplaintError("Complaint must be in review")
    if not evaluation["requires_human_review"]:
        raise ComplaintError("The active policy does not require a human review")
    if evaluation["outcome"] in {"request_information", "block_resolution"} and outcome == "approve":
        raise ComplaintError("The policy does not permit approval for this complaint")
    if not comment.strip():
        raise ComplaintError("A review comment is required")
    previous_state = request.status
    if outcome == "reject":
        request.status = "rejected"
    _event(db, tenant_id, request_id, actor.id, "complaint_reviewed", {
        "outcome": outcome, "status": request.status, "comment": comment.strip()[:1000],
        "policy_id": evaluation["policy_id"], "policy_version": evaluation["policy_version"],
    }, previous_state)
    db.commit()
    return {"request_id": str(request.id), "status": request.status, "outcome": outcome}


def resolve_complaint(db: Session, tenant_id: UUID, actor_id: UUID, request_id: UUID, action: str, comment: str):
    actor, request, roles = _context(db, tenant_id, actor_id, request_id)
    evaluation = _current_policy_evaluation(db, tenant_id, request)
    if not set(roles).intersection(evaluation["required_reviewer_roles"]) or actor.id == request.submitted_by:
        raise ComplaintForbidden("Complaint resolution requires a non-owner with a policy-required role")
    latest_review = db.scalar(select(RequestEvent).where(
        RequestEvent.tenant_id == tenant_id,
        RequestEvent.request_id == request_id,
        RequestEvent.event_type == "complaint_reviewed",
    ).order_by(RequestEvent.created_at.desc(), RequestEvent.id.desc()).limit(1))
    if evaluation["outcome"] in {"reject", "block_resolution", "request_information"}:
        raise ComplaintError("The active policy blocks complaint resolution")
    if action not in evaluation["allowed_resolution_actions"]:
        raise ComplaintError("The requested resolution action is prohibited by policy")
    review_data = latest_review.event_data or {} if latest_review else {}
    review_matches_policy = (
        review_data.get("policy_id") == evaluation["policy_id"]
        and review_data.get("policy_version") == evaluation["policy_version"]
    )
    if (evaluation["requires_human_review"]
            and (latest_review is None or review_data.get("outcome") != "approve" or not review_matches_policy)
            or request.status != "in_review"):
        raise ComplaintError("An approved, in-review complaint is required before resolution")
    if action not in {"close_with_response", "escalate"} or not comment.strip():
        raise ComplaintError("A supported resolution action and comment are required")

    latest_processing = db.scalar(select(RequestEvent).where(
        RequestEvent.tenant_id == tenant_id,
        RequestEvent.request_id == request_id,
        RequestEvent.event_type == "complaint_processed",
    ).order_by(RequestEvent.created_at.desc(), RequestEvent.id.desc()).limit(1))
    latest_escalation = db.scalar(select(RequestEvent).where(
        RequestEvent.tenant_id == tenant_id,
        RequestEvent.request_id == request_id,
        RequestEvent.event_type == "complaint_escalated",
    ).order_by(RequestEvent.created_at.desc(), RequestEvent.id.desc()).limit(1))
    if action == "escalate":
        if (latest_escalation is not None and latest_processing is not None
                and (latest_escalation.event_data or {}).get("processing_event_id")
                == str(latest_processing.id)):
            raise ComplaintError("Complaint has already been escalated for this evaluation")

    previous_state = request.status
    request.status = "completed" if action == "close_with_response" else "in_review"
    escalation_status = "escalated" if action == "escalate" or latest_escalation is not None else None
    _event(db, tenant_id, request_id, actor.id,
        "complaint_escalated" if action == "escalate" else "complaint_resolved", {
        "action": action, "status": request.status, "comment": comment.strip()[:1000],
        "outcome": "escalated" if action == "escalate" else "completed",
        "escalation_status": escalation_status,
        "policy_id": evaluation["policy_id"],
        "policy_version": evaluation["policy_version"],
        "processing_event_id": str(latest_processing.id) if latest_processing else None,
    }, previous_state)
    db.commit()
    return {
        "request_id": str(request.id), "status": request.status, "action": action,
        "escalation_status": escalation_status,
    }


def _current_policy_evaluation(db: Session, tenant_id: UUID, request: BusinessRequest) -> dict:
    processed = db.scalar(select(RequestEvent).where(
        RequestEvent.tenant_id == tenant_id,
        RequestEvent.request_id == request.id,
        RequestEvent.event_type == "complaint_processed",
    ).order_by(RequestEvent.created_at.desc(), RequestEvent.id.desc()).limit(1))
    recorded = (processed.event_data or {}).get("policy_evaluation") if processed else None
    if not isinstance(recorded, dict):
        raise ComplaintError("Complaint has no valid policy evaluation")
    description = request.payload.get("description", "").lower()
    priority = "critical" if any(term in description for term in ("injury", "unsafe", "safety", "threat", "fraud")) else (
        "high" if any(term in description for term in ("damaged", "broken", "charged twice", "urgent", "unusable")) else "normal"
    )
    category = next((name for name, terms in {
        "product_quality": ("damaged", "broken", "defect"),
        "billing": ("charged", "invoice", "billing"),
        "delivery": ("delivery", "late", "shipment"),
    }.items() if any(term in description for term in terms)), "service")
    try:
        current = evaluate_complaint_policy(db, tenant_id, {
            "classification": category, "priority": priority,
            "category_details": request.payload.get("category_details", {}),
        })
    except DecisionConflict as error:
        raise ComplaintError(str(error)) from error
    if current != recorded:
        raise ComplaintError("The complaint policy changed after evaluation; process it again")
    return current
