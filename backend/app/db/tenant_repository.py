from typing import TypeVar
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import (
    AuditLog,
    BusinessRequest,
    RequestAttachment,
    RequestStatus,
    User,
)
from backend.app.models.entities import utcnow
from backend.app.requests.status import (
    InvalidRequestStatusTransition,
    ensure_allowed_request_status_transition,
)


ModelType = TypeVar("ModelType")


def get_tenant_record(
    db: Session,
    model: type[ModelType],
    tenant_id: UUID,
    record_id: UUID,
) -> ModelType | None:
    statement = select(model).where(
        model.tenant_id == tenant_id,
        model.id == record_id,
    )
    return db.scalar(statement)


def transition_business_request_status(
    db: Session,
    tenant_id: UUID,
    request_id: UUID,
    next_status: RequestStatus,
) -> BusinessRequest | None:
    statement = (
        select(BusinessRequest)
        .where(
            BusinessRequest.tenant_id == tenant_id,
            BusinessRequest.id == request_id,
        )
        .with_for_update()
    )
    request = db.scalar(statement)

    if request is None:
        return None

    if next_status in {
        RequestStatus.APPROVED,
        RequestStatus.REJECTED,
        RequestStatus.COMPLETED,
    }:
        raise InvalidRequestStatusTransition(
            "Approved, rejected, and completed states are controlled by "
            "the Module 8 decision and approval engine"
        )

    ensure_allowed_request_status_transition(
        request.status,
        next_status,
    )
    request.status = next_status.value

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(request)
    return request


def delete_business_request(
    db: Session,
    tenant_id: UUID,
    request_id: UUID,
    actor_user_id: UUID,
) -> bool:
    statement = (
        select(BusinessRequest)
        .where(
            BusinessRequest.tenant_id == tenant_id,
            BusinessRequest.id == request_id,
        )
        .with_for_update()
    )
    request = db.scalar(statement)

    if request is None:
        return False

    audit_log = AuditLog(
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        entity_type="business_request",
        entity_id=request.id,
        action="deleted",
        metadata_json={
            "request_type": request.request_type,
            "status": request.status,
        },
        created_at=utcnow(),
    )

    try:
        db.add(audit_log)
        db.flush()
        db.delete(request)
        db.commit()
    except Exception:
        db.rollback()
        raise

    return True


def get_business_request(
    db: Session,
    tenant_id: UUID,
    request_id: UUID,
) -> BusinessRequest | None:
    return get_tenant_record(
        db,
        BusinessRequest,
        tenant_id,
        request_id,
    )


def get_request_attachment(
    db: Session,
    tenant_id: UUID,
    attachment_id: UUID,
) -> RequestAttachment | None:
    return get_tenant_record(
        db,
        RequestAttachment,
        tenant_id,
        attachment_id,
    )


def get_tenant_user(
    db: Session,
    tenant_id: UUID,
    user_id: UUID,
) -> User | None:
    return get_tenant_record(
        db,
        User,
        tenant_id,
        user_id,
    )
