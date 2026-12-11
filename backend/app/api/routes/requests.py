import json
import math
import re
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from backend.app.data_ingestion.csv_etl import canonical_request_type
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_user
from backend.app.models import BusinessRequest, RequestEvent, RequestStatus, User


router = APIRouter(prefix="/api/v1", tags=["Requests"])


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
    request = BusinessRequest(
        id=uuid4(),
        tenant_id=current_user.tenant_id,
        submitted_by=current_user.id,
        request_type=body.request_type,
        status=RequestStatus.SUBMITTED.value,
        payload=body.payload,
    )
    db.add(request)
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
    db.refresh(request)
    return {
        "id": request.id,
        "tenant_id": request.tenant_id,
        "submitted_by": request.submitted_by,
        "request_type": request.request_type,
        "status": request.status,
        "payload": request.payload,
        "workflow_support": (
            "purchase_request" if request.request_type == "purchase_request"
            else "intake_only"
        ),
        "created_at": request.created_at,
    }
