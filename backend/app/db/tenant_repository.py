from typing import TypeVar
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import (
    BusinessRequest,
    RequestAttachment,
    User,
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


def update_tenant_record(
    db: Session,
    model: type[ModelType],
    tenant_id: UUID,
    record_id: UUID,
    **changes,
) -> ModelType | None:
    record = get_tenant_record(db, model, tenant_id, record_id)

    if record is None:
        return None

    for field, value in changes.items():
        if hasattr(record, field):
            setattr(record, field, value)

    db.commit()
    db.refresh(record)
    return record


def delete_tenant_record(
    db: Session,
    model: type[ModelType],
    tenant_id: UUID,
    record_id: UUID,
) -> bool:
    record = get_tenant_record(db, model, tenant_id, record_id)

    if record is None:
        return False

    db.delete(record)
    db.commit()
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
