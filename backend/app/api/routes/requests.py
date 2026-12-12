import json
import hashlib
import math
import re
from typing import Any
from uuid import uuid4
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.data_ingestion.csv_etl import canonical_request_type
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_user
from backend.app.models import BusinessRequest, RequestEvent, RequestStatus, User


router = APIRouter(prefix="/api/v1", tags=["Requests"])

CATEGORY_REQUIRED_FIELDS = {
    "customer_complaint": ("customer_reference", "product_or_service"),
    "financial_transaction": ("transaction_reference", "counterparty"),
    "employee_request": ("request_kind",),
    "vendor_invoice": ("vendor_id", "invoice_number", "invoice_date"),
    "operational_issue": ("affected_service", "severity"),
}


def _transaction_identity_key(request_type: str, payload: dict) -> str | None:
    details = payload.get("category_details") or {}
    if request_type == "financial_transaction":
        values = {
            "external_transaction_id": str(
                payload.get("external_transaction_id") or details["transaction_reference"]
            ).strip()
        }
    elif request_type == "vendor_invoice":
        values = {
            "vendor_id": str(payload.get("vendor_id") or details["vendor_id"]).strip(),
            "invoice_number": str(payload.get("invoice_number") or details["invoice_number"]).strip(),
        }
    else:
        return None
    encoded = json.dumps(
        {"request_type": request_type, "identity": values},
        sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _validate_category_details(request_type: str, payload: dict) -> None:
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
        raise ValueError(
            "payload.category_details requires: " + ", ".join(missing)
        )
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
        if (not isinstance(evidence, list) or len(evidence) > 30
                or any(not isinstance(item, str) or not item.strip() or len(item) > 80 for item in evidence)):
            raise ValueError("evidence must be a list of at most 30 non-empty labels")
        if len({item.strip().casefold() for item in evidence}) != len(evidence):
            raise ValueError("evidence labels must be unique")
    if request_type == "financial_transaction" or request_type == "vendor_invoice":
        amount = payload.get("amount")
        if (isinstance(amount, bool) or not isinstance(amount, (int, float))
                or not math.isfinite(float(amount)) or not 0 < float(amount) <= 1e12):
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
        if po is not None and (not isinstance(po, str) or not po.strip() or len(po) > 120):
            raise ValueError("purchase_order must be a non-empty reference of at most 120 characters")
    if request_type == "operational_issue":
        if not isinstance(details["severity"], str) or details["severity"] not in {"low", "medium", "high", "critical"}:
            raise ValueError("severity must be low, medium, high, or critical")


class RequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_type: str = Field(min_length=1, max_length=80)
    payload: dict[str, Any] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def validate_request(self):
        try:
            request_type = canonical_request_type(self.request_type)
        except ValueError as error:
            raise ValueError(str(error)) from error
        self.request_type = request_type
        _validate_category_details(request_type, self.payload)

        title = self.payload.get("title")
        description = self.payload.get("description")
        if not isinstance(title, str) or not title.strip() or len(title) > 300:
            raise ValueError("payload.title must contain 1-300 characters")
        if (
            not isinstance(description, str)
            or not description.strip()
            or len(description) > 5000
        ):
            raise ValueError("payload.description must contain 1-5000 characters")

        amount = self.payload.get("amount")
        if request_type == "purchase_request" or amount is not None:
            try:
                numeric_amount = float(amount)
            except (TypeError, ValueError, OverflowError) as error:
                raise ValueError(
                    "payload.amount must be a positive finite number"
                ) from error
            if (
                isinstance(amount, bool)
                or not isinstance(amount, (int, float))
                or not math.isfinite(numeric_amount)
                or not 0 < numeric_amount <= 1e12
            ):
                raise ValueError("payload.amount must be a positive finite number")
        currency = self.payload.get("currency")
        if request_type == "purchase_request" and currency is None:
            raise ValueError("payload.currency is required for purchase requests")
        if currency is not None:
            if not isinstance(currency, str) or not re.fullmatch(
                r"[A-Za-z]{3}",
                currency,
            ):
                raise ValueError("payload.currency must be a three-letter code")
            self.payload["currency"] = currency.upper()

        self.payload["title"] = title.strip()
        self.payload["description"] = description.strip()
        try:
            serialized = json.dumps(
                self.payload,
                separators=(",", ":"),
                ensure_ascii=True,
                allow_nan=False,
            )
        except (TypeError, ValueError) as error:
            raise ValueError("payload must contain JSON-compatible values") from error
        if len(serialized) > 20_000:
            raise ValueError("payload exceeds the size limit")
        return self


# Keep the previous schema name importable for callers and existing tests.
PurchaseRequestCreate = RequestCreate


@router.post("/requests", status_code=status.HTTP_201_CREATED)
def create_business_request(
    body: RequestCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    identity_key = _transaction_identity_key(body.request_type, body.payload)
    request = BusinessRequest(
        id=uuid4(),
        tenant_id=current_user.tenant_id,
        submitted_by=current_user.id,
        request_type=body.request_type,
        status=RequestStatus.SUBMITTED.value,
        payload=body.payload,
        import_identity_key=identity_key,
    )
    db.add(request)
    try:
        db.flush()
        db.add(
            RequestEvent(
                id=uuid4(),
                tenant_id=current_user.tenant_id,
                request_id=request.id,
                actor_user_id=current_user.id,
                event_type="submitted",
                event_data={"request_type": request.request_type},
                new_state=request.status,
            )
        )
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if identity_key:
            existing = db.scalar(select(BusinessRequest.id).where(
                BusinessRequest.tenant_id == current_user.tenant_id,
                BusinessRequest.request_type == body.request_type,
                BusinessRequest.import_identity_key == identity_key,
            ))
            if existing is not None:
                raise HTTPException(
                    status_code=409,
                    detail="A request with this transaction or invoice identity already exists",
                ) from error
        raise
    db.refresh(request)
    return {
        "id": request.id,
        "tenant_id": request.tenant_id,
        "submitted_by": request.submitted_by,
        "request_type": request.request_type,
        "status": request.status,
        "payload": request.payload,
        "workflow_support": (
            "purchase_request" if request.request_type == "purchase_request" else
            "manual_complaint_triage" if request.request_type == "customer_complaint" else
            "manual_financial_review" if request.request_type == "financial_transaction" else
            "manual_employee_review" if request.request_type == "employee_request" else
            "manual_invoice_review" if request.request_type == "vendor_invoice" else
            "manual_incident_review" if request.request_type == "operational_issue" else
            "intake_only"
        ),
        "created_at": request.created_at,
    }
