from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_tenant_id, get_current_user
from backend.app.models import User
from backend.app.requests.complaints import (
    ComplaintError,
    ComplaintForbidden,
    process_complaint,
    resolve_complaint,
    review_complaint,
)

router = APIRouter(prefix="/api/v1/complaints", tags=["Customer Complaints"])


class ComplaintReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: str = Field(pattern=r"^(approve|reject|request_information)$")
    comment: str = Field(min_length=1, max_length=1000)


class ComplaintResolution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(pattern=r"^(close_with_response|escalate)$")
    comment: str = Field(min_length=1, max_length=1000)


def _translate(error):
    if isinstance(error, ComplaintForbidden):
        raise HTTPException(status_code=403, detail=str(error)) from error
    if isinstance(error, ComplaintError):
        raise HTTPException(status_code=409, detail=str(error)) from error
    raise HTTPException(status_code=404, detail="Complaint not found") from error


@router.post("/{request_id}/process")
def process(request_id: UUID, actor: User = Depends(get_current_user),
            tenant_id: UUID = Depends(get_current_tenant_id), db: Session = Depends(get_db)):
    try:
        return process_complaint(db, tenant_id, actor.id, request_id)
    except (ComplaintError, ComplaintForbidden, LookupError) as error:
        _translate(error)


@router.post("/{request_id}/review")
def review(request_id: UUID, body: ComplaintReview,
           actor: User = Depends(get_current_user),
           tenant_id: UUID = Depends(get_current_tenant_id), db: Session = Depends(get_db)):
    try:
        return review_complaint(db, tenant_id, actor.id, request_id, body.outcome, body.comment)
    except (ComplaintError, ComplaintForbidden, LookupError) as error:
        _translate(error)


@router.post("/{request_id}/resolve")
def resolve(request_id: UUID, body: ComplaintResolution,
            actor: User = Depends(get_current_user),
            tenant_id: UUID = Depends(get_current_tenant_id), db: Session = Depends(get_db)):
    try:
        return resolve_complaint(db, tenant_id, actor.id, request_id, body.action, body.comment)
    except (ComplaintError, ComplaintForbidden, LookupError) as error:
        _translate(error)
