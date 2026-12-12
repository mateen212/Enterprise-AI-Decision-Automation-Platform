"""Tenant-scoped financial transaction review and mock execution."""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import re
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.audit.service import append_audit_event
from backend.app.identity.service import get_user_roles
from backend.app.models import (
    AutomationAction,
    BusinessRequest,
    Decision,
    Policy,
    RequestEvent,
    Role,
    Tenant,
    User,
)


POLICY_TYPE = "financial_transaction"
REVIEW_ROLES = {"admin", "approver"}
EXECUTION_ROLES = {"admin", "approver"}
RISK_LEVELS = {"low", "moderate", "high"}
ACTION_TYPE = "mock_financial_transaction"


class FinancialWorkflowError(ValueError):
    pass


class FinancialWorkflowForbidden(PermissionError):
    pass


class FinancialPolicyError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _actor_and_request(db: Session, tenant_id: UUID, actor_id: UUID, request_id: UUID):
    tenant = db.scalar(select(Tenant).where(Tenant.id == tenant_id, Tenant.status == "active"))
    actor = db.scalar(select(User).where(
        User.id == actor_id, User.tenant_id == tenant_id, User.status == "active"
    ))
    request = db.scalar(select(BusinessRequest).where(
        BusinessRequest.id == request_id,
        BusinessRequest.tenant_id == tenant_id,
        BusinessRequest.request_type == POLICY_TYPE,
    ).with_for_update())
    if tenant is None or actor is None or request is None:
        raise LookupError("Financial transaction not found")
    return tenant, actor, request, set(get_user_roles(db, actor_id, tenant_id))


def _audit(db: Session, tenant_id: UUID, actor_id: UUID, entity_id: UUID,
           event_type: str, outcome: str, metadata: dict, *,
           entity_type: str = "business_request", request_id: UUID | None = None) -> None:
    append_audit_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        entity_type=entity_type,
        entity_id=entity_id,
        event_type=event_type,
        source="financial_transaction_workflow",
        request_id=request_id,
        metadata=metadata,
        outcome=outcome,
    )


def _record_event(db: Session, tenant_id: UUID, actor_id: UUID, request: BusinessRequest,
                  event_type: str, data: dict, *, old_status: str | None = None) -> RequestEvent:
    event = RequestEvent(
        id=uuid4(),
        tenant_id=tenant_id,
        request_id=request.id,
        actor_user_id=actor_id,
        event_type=event_type,
        event_data=data,
        previous_state=old_status if old_status is not None else request.status,
        new_state=data.get("status", request.status),
    )
    db.add(event)
    _audit(
        db, tenant_id, actor_id, request.id, event_type,
        str(data.get("outcome", data.get("action", "recorded"))),
        {key: data[key] for key in (
            "status", "outcome", "action", "policy_id", "policy_version", "risk_level"
        ) if key in data}, request_id=request.id,
    )
    return event


def validate_financial_policy(db: Session, rules: dict) -> dict:
    """Validate tenant-configured risk limits and ordered risk rules.

    All non-rejected transactions require a human approval. A policy cannot
    switch that separation-of-duties requirement off.
    """
    if not isinstance(rules, dict) or set(rules) != {
        "maximum_amount", "restricted_currencies", "required_reviewer_roles", "risk_rules"
    }:
        raise FinancialPolicyError("Financial policy must contain exactly the supported fields")

    maximum = rules["maximum_amount"]
    if maximum is not None:
        try:
            maximum_decimal = Decimal(str(maximum))
        except (InvalidOperation, ValueError):
            raise FinancialPolicyError("maximum_amount must be a positive finite number or null") from None
        if not maximum_decimal.is_finite() or maximum_decimal <= 0:
            raise FinancialPolicyError("maximum_amount must be a positive finite number or null")
        maximum = float(maximum_decimal)

    currencies = rules["restricted_currencies"]
    if (not isinstance(currencies, list) or len(currencies) > 100
            or any(not isinstance(item, str) or re.fullmatch(r"[A-Za-z]{3}", item) is None for item in currencies)):
        raise FinancialPolicyError("restricted_currencies must contain three-letter currency codes")
    currencies = sorted({item.upper() for item in currencies})

    roles = rules["required_reviewer_roles"]
    if (not isinstance(roles, list) or not roles
            or any(not isinstance(item, str) or item not in REVIEW_ROLES for item in roles)
            or len(set(roles)) != len(roles)):
        raise FinancialPolicyError("required_reviewer_roles must contain admin and/or approver")
    existing_roles = set(db.scalars(select(Role.name).where(Role.name.in_(roles))).all())
    if existing_roles != set(roles):
        raise FinancialPolicyError("required_reviewer_roles references an unknown role")

    risk_rules = rules["risk_rules"]
    if not isinstance(risk_rules, list) or len(risk_rules) > 100:
        raise FinancialPolicyError("risk_rules must be a list containing at most 100 entries")
    normalized = []
    ids = set()
    for rule in risk_rules:
        if (not isinstance(rule, dict) or set(rule) - {"id", "when", "risk_level", "explanation"}
                or not {"id", "when", "risk_level"}.issubset(rule)):
            raise FinancialPolicyError("Each risk rule requires id, when, and risk_level")
        rule_id = rule["id"]
        when = rule["when"]
        risk = rule["risk_level"]
        if not isinstance(rule_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,80}", rule_id) is None or rule_id in ids:
            raise FinancialPolicyError("Risk rule identifiers must be unique simple names")
        ids.add(rule_id)
        if not isinstance(when, dict) or set(when) - {"amount_min", "amount_max", "currencies"} or not when:
            raise FinancialPolicyError(f"Risk rule {rule_id} has unsupported conditions")
        condition = {}
        for field in ("amount_min", "amount_max"):
            if field in when:
                value = when[field]
                try:
                    number = float(value)
                except (TypeError, ValueError, OverflowError):
                    raise FinancialPolicyError(f"Risk rule {rule_id} {field} must be finite and positive") from None
                if isinstance(value, bool) or not math.isfinite(number) or number <= 0:
                    raise FinancialPolicyError(f"Risk rule {rule_id} {field} must be finite and positive")
                condition[field] = number
        if ("amount_min" in condition and "amount_max" in condition
                and condition["amount_min"] > condition["amount_max"]):
            raise FinancialPolicyError(f"Risk rule {rule_id} has an inverted amount range")
        if "currencies" in when:
            values = when["currencies"]
            if (not isinstance(values, list) or not values
                    or any(not isinstance(item, str) or re.fullmatch(r"[A-Za-z]{3}", item) is None for item in values)):
                raise FinancialPolicyError(f"Risk rule {rule_id} currencies are invalid")
            condition["currencies"] = sorted({item.upper() for item in values})
        if risk not in RISK_LEVELS:
            raise FinancialPolicyError(f"Risk rule {rule_id} risk_level is invalid")
        explanation = rule.get("explanation", "")
        if not isinstance(explanation, str) or len(explanation) > 500:
            raise FinancialPolicyError(f"Risk rule {rule_id} explanation is too long")
        normalized.append({"id": rule_id, "when": condition, "risk_level": risk,
                           "explanation": explanation.strip()})
    return {
        "maximum_amount": maximum,
        "restricted_currencies": currencies,
        "required_reviewer_roles": list(roles),
        "risk_rules": normalized,
    }


def upsert_financial_policy(db: Session, tenant_id: UUID, actor_id: UUID,
                            rules: dict, version: str) -> Policy:
    _tenant_admin(db, tenant_id, actor_id)
    if re.fullmatch(r"v[0-9]+(?:\.[0-9]+)?", version.strip()) is None:
        raise FinancialPolicyError("Policy version must use v<major> or v<major>.<minor>")
    normalized = validate_financial_policy(db, rules)
    existing = db.scalar(select(Policy).where(
        Policy.tenant_id == tenant_id,
        Policy.policy_type == POLICY_TYPE,
        Policy.version == version.strip(),
    ))
    if existing:
        if existing.rules != normalized:
            raise FinancialPolicyError("An existing financial policy version is immutable")
        return existing
    policy = Policy(
        id=uuid4(), tenant_id=tenant_id, policy_type=POLICY_TYPE,
        version=version.strip(), rules=normalized, active=False, effective_at=_now(),
    )
    db.add(policy)
    db.flush()
    _audit(db, tenant_id, actor_id, policy.id, "financial_policy_created", "created",
           {"policy_version": policy.version}, entity_type="policy")
    db.commit()
    db.refresh(policy)
    return policy


def _tenant_admin(db: Session, tenant_id: UUID, actor_id: UUID) -> Tenant:
    tenant = db.scalar(select(Tenant).where(
        Tenant.id == tenant_id, Tenant.status == "active"
    ).with_for_update())
    actor = db.scalar(select(User).where(
        User.id == actor_id, User.tenant_id == tenant_id, User.status == "active"
    ))
    if tenant is None or actor is None:
        raise FinancialWorkflowForbidden("Actor or tenant is inactive")
    if "admin" not in set(get_user_roles(db, actor_id, tenant_id)):
        raise FinancialWorkflowForbidden("Tenant admin role is required")
    return tenant


def activate_financial_policy(db: Session, tenant_id: UUID, actor_id: UUID,
                              policy_id: UUID) -> Policy:
    tenant = _tenant_admin(db, tenant_id, actor_id)
    policy = db.scalar(select(Policy).where(
        Policy.id == policy_id, Policy.tenant_id == tenant.id,
        Policy.policy_type == POLICY_TYPE,
    ).with_for_update())
    if policy is None:
        raise LookupError("Financial policy not found")
    policy.rules = validate_financial_policy(db, policy.rules)
    now = _now()
    if policy.expires_at is not None and policy.expires_at <= now:
        raise FinancialPolicyError("Expired financial policy cannot be activated")
    active = db.scalar(select(Policy).where(
        Policy.tenant_id == tenant_id, Policy.policy_type == POLICY_TYPE,
        Policy.active.is_(True), Policy.id != policy.id,
    ).with_for_update())
    if active:
        active.active = False
        active.deactivated_at = now
        _audit(db, tenant_id, actor_id, active.id, "financial_policy_superseded", "superseded",
               {"policy_version": active.version, "replacement_version": policy.version},
               entity_type="policy")
        db.flush()
    policy.active = True
    policy.activated_at = now
    policy.deactivated_at = None
    _audit(db, tenant_id, actor_id, policy.id, "financial_policy_activated", "active",
           {"policy_version": policy.version}, entity_type="policy")
    db.commit()
    db.refresh(policy)
    return policy


def list_financial_policies(db: Session, tenant_id: UUID) -> list[Policy]:
    return list(db.scalars(select(Policy).where(
        Policy.tenant_id == tenant_id, Policy.policy_type == POLICY_TYPE,
    ).order_by(Policy.created_at.desc(), Policy.version.desc())).all())


def _evaluate(db: Session, tenant_id: UUID, request: BusinessRequest) -> dict:
    now = _now()
    policy = db.scalar(select(Policy).where(
        Policy.tenant_id == tenant_id,
        Policy.policy_type == POLICY_TYPE,
        Policy.active.is_(True),
        Policy.effective_at <= now,
        (Policy.expires_at.is_(None)) | (Policy.expires_at > now),
    ))
    if policy is None:
        raise FinancialPolicyError("No effective active financial transaction policy exists")
    rules = validate_financial_policy(db, policy.rules)
    amount = float(request.payload["amount"])
    currency = request.payload["currency"].upper()
    if rules["maximum_amount"] is not None and amount > rules["maximum_amount"]:
        outcome, risk, matched_id = "reject", "high", "maximum_amount"
        explanation = "Amount exceeds the tenant's configured transaction limit."
    elif currency in rules["restricted_currencies"]:
        outcome, risk, matched_id = "reject", "high", "restricted_currency"
        explanation = "Currency is restricted by the tenant's active policy."
    else:
        details = request.payload["category_details"]

        def matches(conditions):
            if "amount_min" in conditions and amount < conditions["amount_min"]:
                return False
            if "amount_max" in conditions and amount > conditions["amount_max"]:
                return False
            if "currencies" in conditions and currency not in conditions["currencies"]:
                return False
            return True

        matched = next((rule for rule in rules["risk_rules"] if matches(rule["when"])), None)
        risk = matched["risk_level"] if matched else "moderate"
        matched_id = matched["id"] if matched else None
        explanation = matched["explanation"] if matched and matched["explanation"] else (
            f"Matched risk rule {matched_id}." if matched_id else "No risk rule matched; review is required by default."
        )
        outcome = "require_human_review"
    return {
        "policy_id": str(policy.id), "policy_version": policy.version,
        "outcome": outcome, "risk_level": risk, "matched_rule_id": matched_id,
        "required_reviewer_roles": rules["required_reviewer_roles"],
        "requires_human_review": True, "explanation": explanation,
        "maximum_amount": rules["maximum_amount"],
    }


def process_financial_transaction(db: Session, tenant_id: UUID,
                                  actor_id: UUID, request_id: UUID) -> dict:
    _, actor, request, roles = _actor_and_request(db, tenant_id, actor_id, request_id)
    if not roles.intersection({"admin", "decision_evaluator"}):
        raise FinancialWorkflowForbidden("Transaction evaluation requires an evaluator")
    if request.status != "submitted":
        raise FinancialWorkflowError("Transaction must be submitted before evaluation")
    evaluation = _evaluate(db, tenant_id, request)
    old_status = request.status
    request.status = "rejected" if evaluation["outcome"] == "reject" else "in_review"
    result = {"status": request.status, "classification": "financial_transaction",
              "policy_evaluation": evaluation, "risk_level": evaluation["risk_level"],
              "requires_human_review": True}
    _record_event(db, tenant_id, actor.id, request, "financial_transaction_evaluated",
                  result, old_status=old_status)
    db.commit()
    return result


def _current_evaluation(db: Session, tenant_id: UUID, request: BusinessRequest) -> dict:
    event = db.scalar(select(RequestEvent).where(
        RequestEvent.tenant_id == tenant_id,
        RequestEvent.request_id == request.id,
        RequestEvent.event_type == "financial_transaction_evaluated",
    ).order_by(RequestEvent.created_at.desc(), RequestEvent.id.desc()).limit(1))
    recorded = ((event.event_data or {}).get("policy_evaluation") if event else None)
    if not isinstance(recorded, dict):
        raise FinancialWorkflowError("Transaction has no policy evaluation")
    current = _evaluate(db, tenant_id, request)
    if current != recorded:
        raise FinancialWorkflowError("Financial policy changed; re-evaluate before review or execution")
    return current


def review_financial_transaction(db: Session, tenant_id: UUID, actor_id: UUID,
                                 request_id: UUID, outcome: str, comment: str) -> dict:
    _, actor, request, roles = _actor_and_request(db, tenant_id, actor_id, request_id)
    evaluation = _current_evaluation(db, tenant_id, request)
    if not roles.intersection(evaluation["required_reviewer_roles"]) or actor.id == request.submitted_by:
        raise FinancialWorkflowForbidden("A non-owner with a policy-required reviewer role is required")
    if request.status != "in_review":
        raise FinancialWorkflowError("Transaction must be in review")
    if outcome not in {"approve", "reject"} or not comment.strip():
        raise FinancialWorkflowError("Review must approve or reject and include a comment")
    if evaluation["outcome"] != "require_human_review":
        raise FinancialWorkflowError("Policy outcome does not permit manual approval")
    previous = request.status
    if outcome == "reject":
        request.status = "rejected"
    else:
        request.status = "approved"
    data = {"outcome": outcome, "status": request.status,
            "comment": comment.strip()[:1000], "policy_id": evaluation["policy_id"],
            "policy_version": evaluation["policy_version"]}
    _record_event(db, tenant_id, actor.id, request, "financial_transaction_reviewed", data,
                  old_status=previous)
    db.commit()
    return {"request_id": str(request.id), "status": request.status, "outcome": outcome}


def execute_mock_financial_transaction(db: Session, tenant_id: UUID,
                                       actor_id: UUID, request_id: UUID) -> dict:
    _, actor, request, roles = _actor_and_request(db, tenant_id, actor_id, request_id)
    if not roles.intersection(EXECUTION_ROLES) or actor.id == request.submitted_by:
        raise FinancialWorkflowForbidden("Mock execution requires an authorized non-owner reviewer")
    existing = db.scalar(select(AutomationAction).where(
        AutomationAction.tenant_id == tenant_id,
        AutomationAction.request_id == request.id,
        AutomationAction.action_type == ACTION_TYPE,
    ).with_for_update())
    payload_json = json.dumps(request.payload, sort_keys=True, separators=(",", ":"),
                              ensure_ascii=True, allow_nan=False)
    payload_hash = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
    if existing is not None:
        if existing.payload_hash != payload_hash:
            raise FinancialWorkflowError("Transaction payload changed after mock action creation")
        return {"request_id": str(request.id), "status": request.status,
                "action_id": str(existing.id), "action_status": existing.status,
                "result": existing.result, "idempotent_replay": True}

    evaluation = _current_evaluation(db, tenant_id, request)
    if request.status != "approved":
        raise FinancialWorkflowError("An approved transaction is required before mock execution")
    latest_review = db.scalar(select(RequestEvent).where(
        RequestEvent.tenant_id == tenant_id,
        RequestEvent.request_id == request.id,
        RequestEvent.event_type == "financial_transaction_reviewed",
    ).order_by(RequestEvent.created_at.desc(), RequestEvent.id.desc()).limit(1))
    review_data = latest_review.event_data or {} if latest_review else {}
    if (review_data.get("outcome") != "approve"
            or review_data.get("policy_id") != evaluation["policy_id"]
            or review_data.get("policy_version") != evaluation["policy_version"]):
        raise FinancialWorkflowError("A current-policy approval is required before mock execution")

    latest_decision = db.scalar(select(Decision).where(
        Decision.tenant_id == tenant_id, Decision.request_id == request.id,
        Decision.authorization_status == "authoritative",
    ).order_by(Decision.decided_at.desc(), Decision.id.desc()).limit(1))
    if latest_decision is None:
        latest_decision = Decision(
            id=uuid4(), tenant_id=tenant_id, request_id=request.id,
            workflow_run_id=None, outcome="approved", rule_version=evaluation["policy_version"],
            explanation="Human approval under the active financial transaction policy.",
            policy_id=UUID(evaluation["policy_id"]), policy_version=evaluation["policy_version"],
            policy_snapshot=evaluation,
            evidence_snapshot={"risk_level": evaluation["risk_level"]},
            payload_hash=payload_hash, authorization_status="authoritative",
        )
        db.add(latest_decision)
        db.flush()

    action_id = uuid4()
    result = {
        "execution_mode": "mock",
        "transaction_reference": request.payload["category_details"]["transaction_reference"],
        "amount": request.payload["amount"],
        "currency": request.payload["currency"],
        "message": "No external payment or transfer was sent.",
    }
    action = AutomationAction(
        id=action_id, tenant_id=tenant_id, request_id=request.id,
        decision_id=latest_decision.id, policy_id=UUID(evaluation["policy_id"]),
        action_type=ACTION_TYPE, idempotency_key=f"finance:{request.id}",
        status="completed", result=result, payload_hash=payload_hash,
        policy_version=evaluation["policy_version"],
        authorization_snapshot={
            "actor_user_id": str(actor.id), "actor_roles": sorted(roles),
            "decision_id": str(latest_decision.id), "policy_id": evaluation["policy_id"],
            "policy_version": evaluation["policy_version"],
        },
    )
    db.add(action)
    previous = request.status
    request.status = "completed"
    _record_event(db, tenant_id, actor.id, request, "financial_transaction_mock_executed", {
        "status": request.status, "outcome": "completed", "action_id": str(action_id),
        "action": ACTION_TYPE, "policy_id": evaluation["policy_id"],
        "policy_version": evaluation["policy_version"],
    }, old_status=previous)
    db.commit()
    return {"request_id": str(request.id), "status": request.status,
            "action_id": str(action.id), "action_status": action.status,
            "result": action.result, "idempotent_replay": False}
