from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.db.session import get_db
from backend.app.db.tenant_repository import (
    delete_business_request,
    get_request_attachment,
    get_tenant_user as get_scoped_tenant_user,
    transition_business_request_status,
)
from backend.app.identity.dependencies import (
    get_current_tenant_id,
    get_current_user,
    require_roles,
)
from backend.app.identity.authorization import get_accessible_request
from backend.app.models import (
    RequestAttachment,
    RequestStatus,
    User,
)
from backend.app.requests.status import InvalidRequestStatusTransition


router = APIRouter(prefix="/api/v1", tags=["Tenant Records"])


@router.get("/requests/{request_id}")
def get_request(
    request_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    request = get_accessible_request(db, tenant_id, request_id, current_user)

    if request is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business request not found",
        )

    return {
        "id": request.id,
        "tenant_id": request.tenant_id,
        "submitted_by": request.submitted_by,
        "request_type": request.request_type,
        "status": request.status,
        "payload": request.payload,
    }


@router.patch("/requests/{request_id}")
def update_request(
    request_id: UUID,
    status_value: RequestStatus,
    current_user: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    try:
        request = transition_business_request_status(
            db,
            tenant_id,
            request_id,
            status_value,
        )
    except InvalidRequestStatusTransition as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error

    if request is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business request not found",
        )

    return {"id": request.id, "status": request.status}


@router.delete("/requests/{request_id}")
def delete_request(
    request_id: UUID,
    current_user: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    deleted = delete_business_request(
        db,
        tenant_id,
        request_id,
        current_user.id,
    )

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business request not found",
        )

    return {"deleted": True}


@router.get("/requests/{request_id}/attachments/{attachment_id}")
def get_attachment(
    request_id: UUID,
    attachment_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    request = get_accessible_request(db, tenant_id, request_id, current_user)
    attachment = get_request_attachment(db, tenant_id, attachment_id)

    if (
        request is None
        or attachment is None
        or attachment.request_id != request.id
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Attachment not found",
        )

    return {
        "id": attachment.id,
        "tenant_id": attachment.tenant_id,
        "request_id": attachment.request_id,
        "storage_key": attachment.storage_key,
        "content_type": attachment.content_type,
    }


@router.get("/users/{user_id}")
def get_tenant_user(
    user_id: UUID,
    current_user: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    user = get_scoped_tenant_user(db, tenant_id, user_id)

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    return {
        "id": user.id,
        "tenant_id": user.tenant_id,
        "email": user.email,
        "status": user.status,
    }
