import json
import hashlib
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.data_ingestion.csv_etl import canonical_request_type
from backend.app.requests.validation import validate_request_payload
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_user
from backend.app.models import BusinessRequest, RequestEvent, RequestStatus, User


router = APIRouter(prefix="/api/v1", tags=["Requests"])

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
        validate_request_payload(request_type, self.payload)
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
