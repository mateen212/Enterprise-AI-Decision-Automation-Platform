from datetime import datetime, timedelta, timezone
import math
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.models import (
    ApprovalTask,
    AuditLog,
    BusinessRequest,
    Decision,
    LLMAnalysis,
    MLPrediction,
    Policy,
    RequestEvent,
    RequestStatus,
    WorkflowRun,
)


class DecisionNotFound(LookupError):
    pass


class DecisionConflict(ValueError):
    pass


class DecisionForbidden(PermissionError):
    pass


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _audit(
    db: Session,
    tenant_id: UUID,
    actor_user_id: UUID | None,
    entity_type: str,
    entity_id: UUID,
    action: str,
    metadata: dict | None = None,
) -> None:
    db.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            metadata_json=metadata or {},
        )
    )


def validate_purchase_policy(rules: dict) -> dict:
    if not isinstance(rules, dict):
        raise DecisionConflict("Policy rules must be a JSON object")
    allowed = {
        "auto_approve_limit",
        "human_review_above",
        "require_human_review_for_elevated_risk",
        "reject_policy_conflicts",
        "approval_due_hours",
        "approval_roles",
    }
    if set(rules) - allowed:
        raise DecisionConflict("Policy rules contain unsupported fields")

    auto_limit = rules.get("auto_approve_limit")
    human_limit = rules.get("human_review_above")
    if (
        isinstance(auto_limit, bool)
        or not isinstance(auto_limit, (int, float))
        or not math.isfinite(float(auto_limit))
        or float(auto_limit) < 0
    ):
        raise DecisionConflict("auto_approve_limit must be a non-negative number")
    if (
        isinstance(human_limit, bool)
        or not isinstance(human_limit, (int, float))
        or not math.isfinite(float(human_limit))
        or float(human_limit) < 0
    ):
        raise DecisionConflict("human_review_above must be a non-negative number")
    if float(human_limit) < float(auto_limit):
        raise DecisionConflict(
            "human_review_above cannot be lower than auto_approve_limit"
        )
    if not isinstance(
        rules.get("require_human_review_for_elevated_risk", True),
        bool,
    ):
        raise DecisionConflict(
            "require_human_review_for_elevated_risk must be boolean"
        )
    if not isinstance(rules.get("reject_policy_conflicts", True), bool):
        raise DecisionConflict("reject_policy_conflicts must be boolean")
    due_hours = rules.get("approval_due_hours", 72)
    if (
        isinstance(due_hours, bool)
        or not isinstance(due_hours, int)
        or not 1 <= due_hours <= 720
    ):
        raise DecisionConflict("approval_due_hours must be an integer from 1 to 720")
    approval_roles = rules.get("approval_roles", ["admin", "approver"])
    if (
        not isinstance(approval_roles, list)
        or not approval_roles
        or any(
            not isinstance(role, str)
            or not role.strip()
            or len(role) > 80
            for role in approval_roles
        )
    ):
        raise DecisionConflict("approval_roles must contain role names")
    normalized_roles = list(dict.fromkeys(role.strip() for role in approval_roles))
    if not all(role.isalnum() or "_" in role or "-" in role for role in normalized_roles):
        raise DecisionConflict("approval_roles contain invalid role names")
    return {
        "auto_approve_limit": float(auto_limit),
        "human_review_above": float(human_limit),
        "require_human_review_for_elevated_risk": rules[
            "require_human_review_for_elevated_risk"
        ],
        "reject_policy_conflicts": rules["reject_policy_conflicts"],
        "approval_due_hours": due_hours,
        "approval_roles": normalized_roles,
    }


def upsert_purchase_policy(
    db: Session,
    tenant_id: UUID,
    actor_user_id: UUID,
    rules: dict,
    version: str,
) -> Policy:
    version = version.strip()
    if not version or len(version) > 40:
        raise DecisionConflict("Policy version must be 1-40 characters")
    normalized_rules = validate_purchase_policy(rules)
    existing = db.scalar(
        select(Policy).where(
            Policy.tenant_id == tenant_id,
            Policy.policy_type == "purchase_request",
            Policy.version == version,
        )
    )
    if existing is not None:
        existing.rules = normalized_rules
        existing.active = True
        db.flush()
    else:
        existing = Policy(
            tenant_id=tenant_id,
            policy_type="purchase_request",
            version=version,
            rules=normalized_rules,
            active=True,
        )
        db.add(existing)
        db.flush()
    _audit(
        db,
        tenant_id,
        actor_user_id,
        "policy",
        existing.id,
        "policy_updated",
        {"policy_type": "purchase_request", "version": version},
    )
    db.commit()
    db.refresh(existing)
    return existing


def _latest_policy(db: Session, tenant_id: UUID) -> Policy | None:
    return db.scalar(
        select(Policy)
        .where(
            Policy.tenant_id == tenant_id,
            Policy.policy_type == "purchase_request",
            Policy.active.is_(True),
        )
        .order_by(Policy.version.desc(), Policy.created_at.desc())
    )


def _tenant_request_and_workflow(
    db: Session,
    tenant_id: UUID,
    request_id: UUID,
    workflow_run_id: UUID | None,
) -> tuple[BusinessRequest, WorkflowRun | None]:
    request = db.scalar(
        select(BusinessRequest).where(
            BusinessRequest.tenant_id == tenant_id,
            BusinessRequest.id == request_id,
        )
    )
    if request is None:
        raise DecisionNotFound("Business request not found")
    if workflow_run_id is not None:
        run = db.scalar(
            select(WorkflowRun).where(
                WorkflowRun.tenant_id == tenant_id,
                WorkflowRun.id == workflow_run_id,
                WorkflowRun.request_id == request_id,
            )
        )
    else:
        run = db.scalar(
            select(WorkflowRun)
            .where(
                WorkflowRun.tenant_id == tenant_id,
                WorkflowRun.request_id == request_id,
            )
            .order_by(WorkflowRun.started_at.desc(), WorkflowRun.id)
        )
    if run is None:
        raise DecisionNotFound("Workflow run not found")
    if run.status != "ready_for_decision":
        raise DecisionConflict("Workflow is not ready for a decision")
    return request, run


def evaluate_purchase_decision(
    db: Session,
    tenant_id: UUID,
    request_id: UUID,
    *,
    actor_user_id: UUID,
    workflow_run_id: UUID | None = None,
) -> Decision:
    request, run = _tenant_request_and_workflow(
        db,
        tenant_id,
        request_id,
        workflow_run_id,
    )
    if run is None:
        raise DecisionNotFound("Workflow run not found")

    existing = db.scalar(
        select(Decision).where(
            Decision.tenant_id == tenant_id,
            Decision.request_id == request.id,
            Decision.workflow_run_id == run.id,
        )
    )
    if existing is not None:
        return existing

    policy = _latest_policy(db, tenant_id)
    if policy is None:
        outcome = "held"
        explanation = "No active tenant purchase policy; decision is held for review."
        evidence = {"policy": None, "fail_closed": True}
    else:
        rules = validate_purchase_policy(policy.rules)
        amount = request.payload.get("amount")
        try:
            numeric_amount = float(amount)
        except (TypeError, ValueError, OverflowError) as error:
            raise DecisionConflict("Purchase amount is invalid") from error
        if (
            isinstance(amount, bool)
            or not math.isfinite(numeric_amount)
            or numeric_amount < 0
        ):
            raise DecisionConflict("Purchase amount is invalid")

        prediction = db.scalar(
            select(MLPrediction).where(
                MLPrediction.tenant_id == tenant_id,
                MLPrediction.request_id == request.id,
                MLPrediction.workflow_run_id == run.id,
            )
        )
        analysis = db.scalar(
            select(LLMAnalysis).where(
                LLMAnalysis.tenant_id == tenant_id,
                LLMAnalysis.request_id == request.id,
                LLMAnalysis.workflow_run_id == run.id,
            )
        )
        if prediction is not None and prediction.prediction not in {
            "low",
            "elevated",
        }:
            raise DecisionConflict("Stored ML prediction is invalid")
        if analysis is not None:
            result = analysis.result_json
            if not isinstance(result, dict):
                raise DecisionConflict("Stored LLM analysis is invalid")
            risk = result.get("risk_level")
            alignment = result.get("policy_alignment")
            requires_review = result.get("requires_human_review")
            if (
                risk not in {"low", "medium", "high", "unknown"}
                or alignment not in {"aligned", "conflict", "unclear"}
                or not isinstance(requires_review, bool)
            ):
                raise DecisionConflict("Stored LLM analysis is invalid")
        else:
            risk = None
            alignment = None
            requires_review = True

        elevated = prediction is not None and prediction.prediction == "elevated"
        policy_conflict = alignment == "conflict"
        evidence = {
            "policy": {
                "id": str(policy.id),
                "version": policy.version,
                "rules": rules,
            },
            "amount": numeric_amount,
            "ml_prediction": (
                prediction.prediction if prediction is not None else None
            ),
            "llm_risk_level": risk,
            "llm_policy_alignment": alignment,
        }

        if rules["reject_policy_conflicts"] and policy_conflict:
            outcome = "rejected"
            explanation = "The tenant policy conflicts with the submitted purchase."
        elif (
            numeric_amount > rules["human_review_above"]
            or risk in {"high", "unknown"}
            or (
                rules["require_human_review_for_elevated_risk"]
                and elevated
            )
            or alignment in {"conflict", "unclear"}
            or requires_review
        ):
            outcome = "requires_human_review"
            explanation = "The tenant policy requires human review for this purchase."
        elif numeric_amount <= rules["auto_approve_limit"]:
            outcome = "approved"
            explanation = "The purchase is within the tenant policy and may proceed."
        else:
            outcome = "held"
            explanation = (
                "The purchase does not meet the tenant policy for automatic "
                "approval and is held for review."
            )

    decision = Decision(
        tenant_id=tenant_id,
        request_id=request.id,
        workflow_run_id=run.id,
        outcome=outcome,
        rule_version=(
            policy.version if policy is not None else "fail_closed_v1"
        ),
        explanation=explanation,
        decided_at=_utcnow(),
    )
    db.add(decision)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(Decision).where(
                Decision.tenant_id == tenant_id,
                Decision.workflow_run_id == run.id,
            )
        )
        if existing is None:
            raise
        return existing

    approval_metadata = None
    if outcome in {"requires_human_review", "held"}:
        if evidence.get("policy"):
            approval_roles = evidence["policy"]["rules"]["approval_roles"]
            due_hours = evidence["policy"]["rules"]["approval_due_hours"]
        else:
            approval_roles = ["admin", "approver"]
            due_hours = 72
        approval = ApprovalTask(
            tenant_id=tenant_id,
            request_id=request.id,
            decision_id=decision.id,
            assigned_to=None,
            status="pending",
            comments=None,
            due_date=_utcnow() + timedelta(hours=due_hours),
            created_at=_utcnow(),
        )
        db.add(approval)
        db.flush()
        approval_metadata = {
            "decision_id": str(decision.id),
            "approval_roles": approval_roles,
            "due_date": approval.due_date.isoformat(),
        }

    run.metadata_json = {
        **(run.metadata_json or {}),
        "decision_id": str(decision.id),
        "decision_outcome": outcome,
        "decision_authority": "deterministic_policy",
    }
    db.add(
        RequestEvent(
            tenant_id=tenant_id,
            request_id=request.id,
            actor_user_id=actor_user_id,
            event_type="decision_evaluated",
            event_data={
                "decision_id": str(decision.id),
                "outcome": outcome,
                "rule_version": decision.rule_version,
                "evidence": evidence,
            },
            previous_state=request.status,
            new_state=(
                RequestStatus.IN_REVIEW.value
                if outcome in {"requires_human_review", "held"}
                else (
                    RequestStatus.APPROVED.value
                    if outcome == "approved"
                    else RequestStatus.REJECTED.value
                )
            ),
        )
    )
    if outcome == "approved":
        request.status = RequestStatus.APPROVED.value
    elif outcome == "rejected":
        request.status = RequestStatus.REJECTED.value
    else:
        request.status = RequestStatus.IN_REVIEW.value

    _audit(
        db,
        tenant_id,
        actor_user_id,
        "decision",
        decision.id,
        "decision_evaluated",
        {
            "workflow_id": str(run.id),
            "outcome": outcome,
            "rule_version": decision.rule_version,
            "approval": approval_metadata,
        },
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(Decision).where(
                Decision.tenant_id == tenant_id,
                Decision.workflow_run_id == run.id,
            )
        )
        if existing is None:
            raise
        return existing
    db.refresh(decision)
    return decision


def get_decision(
    db: Session,
    tenant_id: UUID,
    decision_id: UUID,
) -> Decision | None:
    return db.scalar(
        select(Decision).where(
            Decision.tenant_id == tenant_id,
            Decision.id == decision_id,
        )
    )


def list_approval_tasks(
    db: Session,
    tenant_id: UUID,
    status_value: str | None = None,
) -> list[ApprovalTask]:
    statement = select(ApprovalTask).where(
        ApprovalTask.tenant_id == tenant_id
    )
    if status_value is not None:
        statement = statement.where(ApprovalTask.status == status_value)
    return list(
        db.scalars(
            statement.order_by(
                ApprovalTask.due_date.asc(),
                ApprovalTask.created_at,
            )
        ).all()
    )


def resolve_approval(
    db: Session,
    tenant_id: UUID,
    approval_id: UUID,
    actor_user_id: UUID,
    actor_roles: set[str],
    outcome: str,
    comments: str | None,
) -> ApprovalTask:
    if outcome not in {"approved", "rejected"}:
        raise DecisionConflict("Approval outcome must be approved or rejected")
    approval = db.scalar(
        select(ApprovalTask)
        .where(
            ApprovalTask.tenant_id == tenant_id,
            ApprovalTask.id == approval_id,
        )
        .with_for_update()
    )
    if approval is None:
        raise DecisionNotFound("Approval task not found")
    if approval.status != "pending":
        raise DecisionConflict("Approval task has already been resolved")
    if approval.assigned_to is not None and approval.assigned_to != actor_user_id:
        raise DecisionForbidden("Approval task is assigned to another user")
    if not actor_roles.intersection({"admin", "approver"}):
        raise DecisionForbidden("Approver role is required")

    request = db.scalar(
        select(BusinessRequest).where(
            BusinessRequest.tenant_id == tenant_id,
            BusinessRequest.id == approval.request_id,
        )
    )
    if request is None:
        raise DecisionNotFound("Business request not found")
    if request.submitted_by == actor_user_id:
        raise DecisionForbidden("A request submitter cannot approve their own request")

    approval.status = outcome
    approval.resolved_at = _utcnow()
    approval.comments = comments
    approval.decision_actor_id = actor_user_id

    decision = db.scalar(
        select(Decision).where(
            Decision.tenant_id == tenant_id,
            Decision.id == approval.decision_id,
        )
    )
    if decision is None:
        raise DecisionNotFound("Decision not found")
    decision.outcome = outcome
    decision.explanation = (
        f"Human approval resolved the request as {outcome}."
        if comments is None
        else f"Human approval resolved the request as {outcome}: {comments}"
    )
    decision.decided_at = _utcnow()
    request.status = (
        RequestStatus.APPROVED.value
        if outcome == "approved"
        else RequestStatus.REJECTED.value
    )
    db.add(
        RequestEvent(
            tenant_id=tenant_id,
            request_id=request.id,
            actor_user_id=actor_user_id,
            event_type="approval_resolved",
            event_data={
                "approval_id": str(approval.id),
                "decision_id": str(decision.id),
                "outcome": outcome,
                "comments": comments,
            },
            previous_state=RequestStatus.IN_REVIEW.value,
            new_state=request.status,
        )
    )
    _audit(
        db,
        tenant_id,
        actor_user_id,
        "approval_task",
        approval.id,
        "approval_resolved",
        {"decision_id": str(decision.id), "outcome": outcome},
    )
    db.commit()
    db.refresh(approval)
    return approval
