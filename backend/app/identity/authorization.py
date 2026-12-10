from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.identity.service import get_user_roles
from backend.app.models import BusinessRequest, User


TENANT_REQUEST_ROLES = frozenset({"admin", "approver", "decision_evaluator"})


def get_accessible_request(
    db: Session,
    tenant_id: UUID,
    request_id: UUID,
    user: User,
) -> BusinessRequest | None:
    request = db.scalar(
        select(BusinessRequest).where(
            BusinessRequest.tenant_id == tenant_id,
            BusinessRequest.id == request_id,
        )
    )
    if request is None:
        return None
    if request.submitted_by == user.id:
        return request
    roles = set(get_user_roles(db, user.id, tenant_id))
    if roles.intersection(TENANT_REQUEST_ROLES):
        return request
    return None
