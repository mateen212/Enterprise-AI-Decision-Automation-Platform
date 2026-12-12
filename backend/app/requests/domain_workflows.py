"""Deterministic tenant-scoped lifecycle for employee, invoice and operations requests.

All external effects are represented by explicitly named mock actions. Policies
may restrict outcomes but cannot grant an actor a role or execution permission.
"""
from datetime import date, datetime, timezone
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
from backend.app.models import AutomationAction, BusinessRequest, Decision, Policy, RequestEvent, Role, Tenant, User

WORKFLOWS = {
    "employee_request": {"policy_type": "employee_request", "action_type": "mock_hr_resolution"},
    "vendor_invoice": {"policy_type": "vendor_invoice", "action_type": "mock_invoice_disposition"},
    "operational_issue": {"policy_type": "operational_issue", "action_type": "mock_incident_resolution"},
}
ALLOWED_ROLES = {"admin", "approver"}


class DomainWorkflowError(ValueError):
    pass


class DomainWorkflowForbidden(PermissionError):
    pass


class DomainPolicyError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc)


def _workflow(request_type):
    try:
        return WORKFLOWS[request_type]
    except KeyError:
        raise DomainWorkflowError("Unsupported workflow type") from None


def _validate_roles(db, roles):
    if (not isinstance(roles, list) or not roles
            or any(not isinstance(role, str) or role not in ALLOWED_ROLES for role in roles)
            or len(set(roles)) != len(roles)):
        raise DomainPolicyError("required_reviewer_roles must be a non-empty list of admin/approver roles")
    found = set(db.scalars(select(Role.name).where(Role.name.in_(roles))).all())
    if found != set(roles):
        raise DomainPolicyError("Policy references a role that is not configured")
    return list(roles)


def validate_domain_policy(db, request_type, rules):
    _workflow(request_type)
    if not isinstance(rules, dict):
        raise DomainPolicyError("Policy rules must be an object")
    roles = _validate_roles(db, rules.get("required_reviewer_roles"))
    if request_type == "employee_request":
        if set(rules) != {"required_reviewer_roles", "maximum_leave_days", "restricted_resources"}:
            raise DomainPolicyError("Employee policy requires required_reviewer_roles, maximum_leave_days, restricted_resources")
        days = rules["maximum_leave_days"]
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 365:
            raise DomainPolicyError("maximum_leave_days must be an integer from 1 to 365")
        resources = rules["restricted_resources"]
        if (not isinstance(resources, list) or len(resources) > 100
                or any(not isinstance(x, str) or not x.strip() or len(x) > 120 for x in resources)):
            raise DomainPolicyError("restricted_resources must be a list of non-empty resource names")
        return {"required_reviewer_roles": roles, "maximum_leave_days": days,
                "restricted_resources": sorted({x.strip().casefold() for x in resources})}
    if request_type == "vendor_invoice":
        if set(rules) != {"required_reviewer_roles", "maximum_amount", "purchase_order_required"}:
            raise DomainPolicyError("Invoice policy requires required_reviewer_roles, maximum_amount, purchase_order_required")
        maximum = rules["maximum_amount"]
        if maximum is not None:
            try: amount = Decimal(str(maximum))
            except (InvalidOperation, ValueError): raise DomainPolicyError("maximum_amount must be positive or null") from None
            if not amount.is_finite() or amount <= 0: raise DomainPolicyError("maximum_amount must be positive or null")
            maximum = float(amount)
        if not isinstance(rules["purchase_order_required"], bool):
            raise DomainPolicyError("purchase_order_required must be boolean")
        return {"required_reviewer_roles": roles, "maximum_amount": maximum,
                "purchase_order_required": rules["purchase_order_required"]}
    if set(rules) != {"required_reviewer_roles", "escalate_severities", "reject_severities"}:
        raise DomainPolicyError("Operations policy requires required_reviewer_roles, escalate_severities, reject_severities")
    allowed = {"low", "medium", "high", "critical"}
    lists = {}
    for field in ("escalate_severities", "reject_severities"):
        values = rules[field]
        if (not isinstance(values, list) or any(not isinstance(x, str) or x not in allowed for x in values)
                or len(values) != len(set(values))):
            raise DomainPolicyError(f"{field} must contain unique supported severity values")
        lists[field] = values
    if set(lists["escalate_severities"]) & set(lists["reject_severities"]):
        raise DomainPolicyError("A severity cannot be both escalated and rejected")
    return {"required_reviewer_roles": roles, **lists}


def _audit(db, tenant_id, actor_id, entity_id, event_type, outcome, metadata, *, entity_type, request_id=None):
    append_audit_event(db, tenant_id=tenant_id, actor_user_id=actor_id, entity_type=entity_type,
        entity_id=entity_id, event_type=event_type, source="domain_workflow", request_id=request_id,
        metadata=metadata, outcome=outcome)


def _event(db, tenant_id, actor_id, request, event_type, data, old_status):
    db.add(RequestEvent(id=uuid4(), tenant_id=tenant_id, request_id=request.id, actor_user_id=actor_id,
        event_type=event_type, event_data=data, previous_state=old_status, new_state=request.status))
    _audit(db, tenant_id, actor_id, request.id, event_type, data.get("outcome", data.get("status", "recorded")),
        {k: data[k] for k in ("status", "outcome", "policy_id", "policy_version", "classification", "severity") if k in data},
        entity_type="business_request", request_id=request.id)


def _tenant_admin(db, tenant_id, actor_id):
    tenant = db.scalar(select(Tenant).where(Tenant.id == tenant_id, Tenant.status == "active").with_for_update())
    actor = db.scalar(select(User).where(User.id == actor_id, User.tenant_id == tenant_id, User.status == "active"))
    if tenant is None or actor is None or "admin" not in set(get_user_roles(db, actor_id, tenant_id)):
        raise DomainWorkflowForbidden("Active tenant administrator role required")
    return tenant


def list_domain_policies(db, tenant_id, request_type):
    config = _workflow(request_type)
    return list(db.scalars(select(Policy).where(Policy.tenant_id == tenant_id,
        Policy.policy_type == config["policy_type"]).order_by(Policy.created_at.desc())).all())


def upsert_domain_policy(db, tenant_id, actor_id, request_type, version, rules):
    config = _workflow(request_type)
    _tenant_admin(db, tenant_id, actor_id)
    version = version.strip()
    if re.fullmatch(r"v[0-9]+(?:\.[0-9]+)?", version) is None:
        raise DomainPolicyError("Policy version must use v<major> or v<major>.<minor>")
    rules = validate_domain_policy(db, request_type, rules)
    existing = db.scalar(select(Policy).where(Policy.tenant_id == tenant_id,
        Policy.policy_type == config["policy_type"], Policy.version == version))
    if existing:
        if existing.rules != rules:
            raise DomainPolicyError("Policy versions are immutable")
        return existing
    policy = Policy(id=uuid4(), tenant_id=tenant_id, policy_type=config["policy_type"], version=version,
        rules=rules, active=False, effective_at=_now())
    db.add(policy); db.flush()
    _audit(db, tenant_id, actor_id, policy.id, f"{request_type}_policy_created", "created",
        {"policy_version": version}, entity_type="policy")
    db.commit(); db.refresh(policy)
    return policy


def activate_domain_policy(db, tenant_id, actor_id, request_type, policy_id):
    config = _workflow(request_type)
    tenant = _tenant_admin(db, tenant_id, actor_id)
    policy = db.scalar(select(Policy).where(Policy.id == policy_id, Policy.tenant_id == tenant.id,
        Policy.policy_type == config["policy_type"]).with_for_update())
    if policy is None: raise LookupError("Policy not found")
    policy.rules = validate_domain_policy(db, request_type, policy.rules)
    now = _now()
    if policy.expires_at and policy.expires_at <= now: raise DomainPolicyError("Expired policy cannot be activated")
    previous = db.scalar(select(Policy).where(Policy.tenant_id == tenant_id,
        Policy.policy_type == config["policy_type"], Policy.active.is_(True), Policy.id != policy.id).with_for_update())
    if previous:
        previous.active = False; previous.deactivated_at = now
        _audit(db, tenant_id, actor_id, previous.id, f"{request_type}_policy_superseded", "superseded",
            {"policy_version": previous.version, "replacement_version": policy.version}, entity_type="policy")
        db.flush()
    policy.active = True; policy.activated_at = now; policy.deactivated_at = None
    _audit(db, tenant_id, actor_id, policy.id, f"{request_type}_policy_activated", "active",
        {"policy_version": policy.version}, entity_type="policy")
    db.commit(); db.refresh(policy)
    return policy


def _evaluate(db, tenant_id, request):
    request_type = request.request_type
    config = _workflow(request_type)
    now = _now()
    policy = db.scalar(select(Policy).where(Policy.tenant_id == tenant_id,
        Policy.policy_type == config["policy_type"], Policy.active.is_(True), Policy.effective_at <= now,
        (Policy.expires_at.is_(None)) | (Policy.expires_at > now)))
    if policy is None: raise DomainPolicyError(f"No effective active {request_type} policy exists")
    rules = validate_domain_policy(db, request_type, policy.rules)
    payload = request.payload
    details = payload.get("category_details") if isinstance(payload, dict) else None
    if not isinstance(details, dict):
        raise DomainWorkflowError("Request data is missing validated category_details; submit it through the request API")
    if request_type == "employee_request":
        kind = details.get("request_kind")
        if kind == "leave":
            try:
                start = date.fromisoformat(details["start_date"]); end = date.fromisoformat(details["end_date"])
            except (KeyError, TypeError, ValueError) as error:
                raise DomainWorkflowError("Stored leave request dates are invalid") from error
            if end < start: raise DomainWorkflowError("Stored leave request has an invalid date range")
        elif kind == "system_access":
            if not isinstance(details.get("requested_resource"), str) or not details["requested_resource"].strip():
                raise DomainWorkflowError("Stored access request is missing a resource name")
        else:
            raise DomainWorkflowError("Stored employee request kind is unsupported")
    elif request_type == "vendor_invoice":
        amount = payload.get("amount")
        if isinstance(amount, bool) or not isinstance(amount, (float, int)) or not math.isfinite(float(amount)) or amount <= 0:
            raise DomainWorkflowError("Stored invoice amount is invalid")
        if not isinstance(payload.get("currency"), str) or re.fullmatch(r"[A-Z]{3}", payload["currency"]) is None:
            raise DomainWorkflowError("Stored invoice currency is invalid")
        if not all(isinstance(details.get(key), str) and details[key].strip() for key in ("vendor_id", "invoice_number", "invoice_date")):
            raise DomainWorkflowError("Stored invoice identity or date fields are invalid")
        try: date.fromisoformat(details["invoice_date"])
        except ValueError as error: raise DomainWorkflowError("Stored invoice date is invalid") from error
        po_reference = details.get("purchase_order", payload.get("purchase_order"))
        if po_reference is not None and (not isinstance(po_reference, str) or not po_reference.strip() or len(po_reference) > 120):
            raise DomainWorkflowError("Stored purchase-order reference is invalid")
    else:
        if not isinstance(details.get("affected_service"), str) or not details["affected_service"].strip():
            raise DomainWorkflowError("Stored issue is missing an affected service")
        if not isinstance(details.get("severity"), str) or details["severity"] not in {"low", "medium", "high", "critical"}:
            raise DomainWorkflowError("Stored issue severity is invalid")
    result = {"policy_id": str(policy.id), "policy_version": policy.version,
        "request_type": request_type,
        "required_reviewer_roles": rules["required_reviewer_roles"], "requires_human_review": True,
        "outcome": "require_human_review", "risk_level": "moderate", "classification": request_type}
    if request_type == "employee_request":
        kind = details["request_kind"]
        result["classification"] = "leave" if kind == "leave" else "system_access"
        if kind == "leave":
            start = date.fromisoformat(details["start_date"]); end = date.fromisoformat(details["end_date"])
            days = (end - start).days + 1
            exceeds = days > rules["maximum_leave_days"]
            result.update({"leave_days": days, "risk_level": "high" if exceeds else "low",
                "outcome": "reject" if exceeds else "require_human_review"})
            result["explanation"] = (f"Requested {days} leave days exceeds the tenant-configured maximum of {rules['maximum_leave_days']}." if exceeds else "Leave request is within configured duration; independent approval is still required.")
        else:
            resource = details["requested_resource"].strip().casefold()
            restricted = resource in rules["restricted_resources"]
            result.update({"resource_restricted": restricted, "risk_level": "high" if restricted else "moderate",
                "outcome": "reject" if restricted else "require_human_review",
                "explanation": "Requested resource is restricted by tenant policy." if restricted else "Access request requires independent review."})
    elif request_type == "vendor_invoice":
        amount = float(payload["amount"]); po = details.get("purchase_order") or payload.get("purchase_order")
        duplicate = db.scalar(select(BusinessRequest.id).where(BusinessRequest.tenant_id == tenant_id,
            BusinessRequest.request_type == request_type, BusinessRequest.id != request.id,
            BusinessRequest.import_identity_key == request.import_identity_key)) if request.import_identity_key else None
        if duplicate:
            result.update({"outcome": "reject", "risk_level": "high", "explanation": "A matching vendor and invoice number already exists."})
        elif rules["maximum_amount"] and amount > rules["maximum_amount"]:
            result.update({"outcome": "reject", "risk_level": "high", "explanation": "Invoice exceeds the configured tenant limit."})
        elif rules["purchase_order_required"] and not po:
            result.update({"outcome": "request_information", "risk_level": "high", "explanation": "A purchase order reference is required by policy."})
        else:
            result.update({"invoice_match_status": "reference_present" if po else "not_configured", "risk_level": "moderate",
                "explanation": "Invoice fields passed deterministic checks; independent accounting review is required. No OCR or external ledger match was performed."})
    else:
        severity = details["severity"]
        result.update({"classification": details["affected_service"].strip().casefold(), "severity": severity})
        if severity in rules["reject_severities"]:
            result.update({"outcome": "reject", "risk_level": "high", "explanation": "Severity is disallowed by tenant policy."})
        elif severity in rules["escalate_severities"]:
            result.update({"outcome": "escalate", "risk_level": "high", "explanation": "Severity matched the tenant escalation policy; priority human response required."})
        else:
            result.update({"risk_level": "high" if severity == "high" else "moderate",
                "explanation": "Issue classified from submitted service and severity; independent review is required."})
    return policy, result


def _context(db, tenant_id, actor_id, request_id):
    tenant = db.scalar(select(Tenant).where(Tenant.id == tenant_id, Tenant.status == "active").with_for_update())
    actor = db.scalar(select(User).where(User.id == actor_id, User.tenant_id == tenant_id, User.status == "active"))
    request = db.scalar(select(BusinessRequest).where(BusinessRequest.id == request_id,
        BusinessRequest.tenant_id == tenant_id, BusinessRequest.request_type.in_(WORKFLOWS)).with_for_update())
    if tenant is None or actor is None or request is None: raise LookupError("Request not found")
    return actor, request, set(get_user_roles(db, actor_id, tenant_id))


def process_domain_request(db, tenant_id, actor_id, request_id):
    actor, request, roles = _context(db, tenant_id, actor_id, request_id)
    if not roles.intersection({"admin", "decision_evaluator"}): raise DomainWorkflowForbidden("Evaluator role required")
    if request.status != "submitted": raise DomainWorkflowError("Request must be submitted before processing")
    policy, evaluation = _evaluate(db, tenant_id, request)
    evaluation["payload_hash"] = hashlib.sha256(json.dumps(request.payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    previous = request.status
    request.status = "rejected" if evaluation["outcome"] == "reject" else "in_review"
    decision = Decision(id=uuid4(), tenant_id=tenant_id, request_id=request.id, outcome=evaluation["outcome"],
        rule_version=policy.version, explanation=evaluation["explanation"], policy_id=policy.id,
        policy_version=policy.version, policy_snapshot=policy.rules, evidence_snapshot=evaluation,
        payload_hash=evaluation["payload_hash"], authorization_status="authoritative")
    db.add(decision); db.flush()
    evaluation["decision_id"] = str(decision.id); evaluation["status"] = request.status
    _event(db, tenant_id, actor.id, request, f"{request.request_type}_processed", evaluation, previous)
    db.commit()
    return evaluation


def _latest(db, tenant_id, request_id, request_type):
    event = db.scalar(select(RequestEvent).where(RequestEvent.tenant_id == tenant_id,
        RequestEvent.request_id == request_id, RequestEvent.event_type == f"{request_type}_processed")
        .order_by(RequestEvent.created_at.desc(), RequestEvent.id.desc()).limit(1))
    evaluation = (event.event_data or {}) if event else None
    if not isinstance(evaluation, dict): raise DomainWorkflowError("Request has not been evaluated")
    request = db.scalar(select(BusinessRequest).where(BusinessRequest.id == request_id, BusinessRequest.tenant_id == tenant_id))
    policy, current = _evaluate(db, tenant_id, request)
    payload_hash = hashlib.sha256(json.dumps(request.payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if (current["policy_id"] != evaluation.get("policy_id")
            or current["policy_version"] != evaluation.get("policy_version")
            or payload_hash != evaluation.get("payload_hash")):
        raise DomainWorkflowError("Request payload or policy changed; request must be evaluated again")
    return event, evaluation, policy


def review_domain_request(db, tenant_id, actor_id, request_id, outcome, comment):
    actor, request, roles = _context(db, tenant_id, actor_id, request_id)
    event, evaluation, policy = _latest(db, tenant_id, request_id, request.request_type)
    if actor.id == request.submitted_by or not roles.intersection(evaluation["required_reviewer_roles"]):
        raise DomainWorkflowForbidden("Independent reviewer with a policy-required role is required")
    if request.status != "in_review" or outcome not in {"approve", "reject", "request_information"}:
        raise DomainWorkflowError("Request is not reviewable or outcome is invalid")
    if evaluation["outcome"] in {"reject", "request_information"} and outcome == "approve":
        raise DomainWorkflowError("Policy outcome does not permit approval")
    if not comment.strip(): raise DomainWorkflowError("Review comment is required")
    previous = request.status
    request.status = "approved" if outcome == "approve" else "rejected" if outcome == "reject" else "in_review"
    evaluation_hash = evaluation["payload_hash"]
    decision = db.scalar(select(Decision).where(Decision.tenant_id == tenant_id,
        Decision.request_id == request_id, Decision.policy_id == policy.id,
        Decision.authorization_status == "authoritative").order_by(Decision.decided_at.desc()).limit(1))
    if decision is None or decision.payload_hash != evaluation_hash: raise DomainWorkflowError("Decision is stale")
    if outcome == "reject": decision.authorization_status = "revoked"; decision.revoked_at = _now()
    _event(db, tenant_id, actor.id, request, f"{request.request_type}_reviewed",
        {"outcome": outcome, "status": request.status, "comment": comment.strip()[:1000],
         "policy_id": str(policy.id), "policy_version": policy.version}, previous)
    db.commit()
    return {"request_id": str(request.id), "status": request.status, "outcome": outcome}


def provide_invoice_information(db, tenant_id, actor_id, request_id, purchase_order):
    actor, request, roles = _context(db, tenant_id, actor_id, request_id)
    if request.request_type != "vendor_invoice" or actor.id != request.submitted_by:
        raise DomainWorkflowForbidden("Only the invoice owner can provide the requested information")
    if request.status != "in_review" or not isinstance(purchase_order, str) or not purchase_order.strip() or len(purchase_order) > 120:
        raise DomainWorkflowError("A valid purchase-order reference is required for an invoice requesting information")
    review = db.scalar(select(RequestEvent).where(RequestEvent.tenant_id == tenant_id,
        RequestEvent.request_id == request_id, RequestEvent.event_type == "vendor_invoice_reviewed")
        .order_by(RequestEvent.created_at.desc(), RequestEvent.id.desc()).limit(1))
    if not review or (review.event_data or {}).get("outcome") != "request_information":
        raise DomainWorkflowError("The reviewer has not requested additional invoice information")
    processed = db.scalar(select(RequestEvent).where(RequestEvent.tenant_id == tenant_id,
        RequestEvent.request_id == request_id, RequestEvent.event_type == "vendor_invoice_processed")
        .order_by(RequestEvent.created_at.desc(), RequestEvent.id.desc()).limit(1))
    current_policy, _ = _evaluate(db, tenant_id, request)
    if not processed or (processed.event_data or {}).get("policy_id") != str(current_policy.id):
        raise DomainWorkflowError("Policy changed; invoice must be processed again before supplying information")
    payload = dict(request.payload); details = dict(payload["category_details"])
    details["purchase_order"] = purchase_order.strip(); payload["category_details"] = details
    request.payload = payload
    request.status = "submitted"
    now = _now()
    for decision in db.scalars(select(Decision).where(Decision.tenant_id == tenant_id,
            Decision.request_id == request_id, Decision.authorization_status == "authoritative")).all():
        decision.authorization_status = "superseded"; decision.superseded_at = now
    _event(db, tenant_id, actor.id, request, "vendor_invoice_information_supplied",
        {"status": "submitted", "field": "purchase_order"}, "in_review")
    db.commit()
    return {"request_id": str(request.id), "status": request.status, "updated_field": "purchase_order"}


def execute_domain_mock(db, tenant_id, actor_id, request_id):
    actor, request, roles = _context(db, tenant_id, actor_id, request_id)
    config = _workflow(request.request_type); action_type = config["action_type"]
    if actor.id == request.submitted_by or not roles.intersection(ALLOWED_ROLES):
        raise DomainWorkflowForbidden("Independent approver or administrator role required")
    existing = db.scalar(select(AutomationAction).where(AutomationAction.tenant_id == tenant_id,
        AutomationAction.request_id == request_id, AutomationAction.action_type == action_type))
    if existing and existing.status == "completed": return {"action_id": str(existing.id), "status": existing.status, "result": existing.result, "idempotent_replay": True}
    if request.status != "approved": raise DomainWorkflowError("Only independently approved requests can execute")
    event, evaluation, policy = _latest(db, tenant_id, request_id, request.request_type)
    review = db.scalar(select(RequestEvent).where(RequestEvent.tenant_id == tenant_id,
        RequestEvent.request_id == request_id, RequestEvent.event_type == f"{request.request_type}_reviewed")
        .order_by(RequestEvent.created_at.desc(), RequestEvent.id.desc()).limit(1))
    if not review or (review.event_data or {}).get("outcome") != "approve": raise DomainWorkflowError("Independent approval is required")
    decision_id = UUID(evaluation["decision_id"])
    decision = db.scalar(select(Decision).where(Decision.id == decision_id, Decision.tenant_id == tenant_id,
        Decision.request_id == request_id, Decision.authorization_status == "authoritative"))
    if decision is None: raise DomainWorkflowError("Decision authority is no longer active")
    payload_hash = hashlib.sha256(json.dumps(request.payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if payload_hash != decision.payload_hash: raise DomainWorkflowError("Request payload changed after decision")
    result = {"mock": True, "action_type": action_type, "request_id": str(request_id), "message": "No external system was contacted."}
    action = AutomationAction(id=uuid4(), tenant_id=tenant_id, request_id=request_id,
        decision_id=decision.id, action_type=action_type, idempotency_key=f"{action_type}:{request_id}",
        status="completed", result=result, policy_id=policy.id, policy_version=policy.version,
        payload_hash=payload_hash, authorization_snapshot={"actor_id": str(actor.id), "role_names": sorted(roles), "review_event_id": str(review.id)})
    db.add(action); previous = request.status; request.status = "completed"
    _event(db, tenant_id, actor.id, request, f"{request.request_type}_mock_executed",
        {"status": request.status, "outcome": "mock_completed", "action_id": str(action.id), "policy_id": str(policy.id), "policy_version": policy.version}, previous)
    db.commit()
    return {"action_id": str(action.id), "status": action.status, "result": action.result, "idempotent_replay": False}
