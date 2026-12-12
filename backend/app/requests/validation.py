"""Canonical validation for business request payloads.

API intake and data imports share this validation so imported requests have
the same category shape and constraints as requests submitted interactively.
"""

import json
import math
import re
from datetime import date
from typing import Any


CATEGORY_REQUIRED_FIELDS = {
    "customer_complaint": ("customer_reference", "product_or_service"),
    "financial_transaction": ("transaction_reference", "counterparty"),
    "employee_request": ("request_kind",),
    "vendor_invoice": ("vendor_id", "invoice_number", "invoice_date"),
    "operational_issue": ("affected_service", "severity"),
}


def validate_category_details(request_type: str, payload: dict[str, Any]) -> None:
    if request_type == "purchase_request":
        return
    details = payload.get("category_details")
    if not isinstance(details, dict):
        raise ValueError("payload.category_details must be an object")
    required = CATEGORY_REQUIRED_FIELDS[request_type]
    missing = [
        name for name in required
        if not isinstance(details.get(name), str) or not details[name].strip()
    ]
    if missing:
        raise ValueError("payload.category_details requires: " + ", ".join(missing))
    if request_type == "customer_complaint":
        impact = details.get("customer_impact")
        if impact is not None and (
            isinstance(impact, bool) or not isinstance(impact, (int, float))
            or not math.isfinite(float(impact)) or not 0 <= float(impact) <= 5
        ):
            raise ValueError("customer_impact must be a number from 0 to 5")
        severity = details.get("severity")
        if severity is not None and severity not in {"normal", "high", "critical"}:
            raise ValueError("complaint severity must be normal, high, or critical")
        evidence = details.get("evidence", [])
        if (
            not isinstance(evidence, list) or len(evidence) > 30
            or any(not isinstance(item, str) or not item.strip() or len(item) > 80 for item in evidence)
        ):
            raise ValueError("evidence must be a list of at most 30 non-empty labels")
        if len({item.strip().casefold() for item in evidence}) != len(evidence):
            raise ValueError("evidence labels must be unique")
    if request_type in {"financial_transaction", "vendor_invoice"}:
        amount = payload.get("amount")
        if (
            isinstance(amount, bool) or not isinstance(amount, (int, float))
            or not math.isfinite(float(amount)) or not 0 < float(amount) <= 1e12
        ):
            raise ValueError("payload.amount must be a positive finite number")
        currency = payload.get("currency")
        if not isinstance(currency, str) or not re.fullmatch(r"[A-Za-z]{3}", currency):
            raise ValueError("payload.currency must be a three-letter code")
        payload["currency"] = currency.upper()
    if request_type == "employee_request":
        kind = details["request_kind"]
        if not isinstance(kind, str) or kind not in {"leave", "system_access"}:
            raise ValueError("request_kind must be leave or system_access")
        if kind == "system_access":
            resource = details.get("requested_resource")
            if not isinstance(resource, str) or not resource.strip() or len(resource) > 120:
                raise ValueError("system_access requests require a resource name of at most 120 characters")
            details["requested_resource"] = resource.strip()
        if kind == "leave":
            parsed = {}
            for field in ("start_date", "end_date"):
                try:
                    if not isinstance(details[field], str):
                        raise TypeError
                    parsed[field] = date.fromisoformat(details[field])
                except (KeyError, TypeError, ValueError) as error:
                    raise ValueError(f"leave requests require ISO {field}") from error
            if parsed["end_date"] < parsed["start_date"]:
                raise ValueError("end_date must not precede start_date")
    if request_type == "vendor_invoice":
        try:
            date.fromisoformat(details["invoice_date"])
        except (TypeError, ValueError) as error:
            raise ValueError("invoice_date must be an ISO date") from error
        po = details.get("purchase_order", payload.get("purchase_order"))
        if po is not None and (
            not isinstance(po, str) or not po.strip() or len(po) > 120
        ):
            raise ValueError("purchase_order must be a non-empty reference of at most 120 characters")
    if request_type == "operational_issue":
        if details["severity"] not in {"low", "medium", "high", "critical"}:
            raise ValueError("severity must be low, medium, high, or critical")


def validate_request_payload(request_type: str, payload: dict[str, Any]) -> None:
    validate_category_details(request_type, payload)
    title = payload.get("title")
    description = payload.get("description")
    if not isinstance(title, str) or not title.strip() or len(title) > 300:
        raise ValueError("payload.title must contain 1-300 characters")
    if not isinstance(description, str) or not description.strip() or len(description) > 5000:
        raise ValueError("payload.description must contain 1-5000 characters")
    amount = payload.get("amount")
    if request_type == "purchase_request" or amount is not None:
        try:
            numeric_amount = float(amount)
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError("payload.amount must be a positive finite number") from error
        if (
            isinstance(amount, bool) or not isinstance(amount, (int, float))
            or not math.isfinite(numeric_amount) or not 0 < numeric_amount <= 1e12
        ):
            raise ValueError("payload.amount must be a positive finite number")
    currency = payload.get("currency")
    if request_type == "purchase_request" and currency is None:
        raise ValueError("payload.currency is required for purchase requests")
    if currency is not None:
        if not isinstance(currency, str) or not re.fullmatch(r"[A-Za-z]{3}", currency):
            raise ValueError("payload.currency must be a three-letter code")
        payload["currency"] = currency.upper()
    payload["title"] = title.strip()
    payload["description"] = description.strip()
    try:
        serialized = json.dumps(payload, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise ValueError("payload must contain JSON-compatible values") from error
    if len(serialized) > 20_000:
        raise ValueError("payload exceeds the size limit")
