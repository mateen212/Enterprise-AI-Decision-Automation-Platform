from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.app.audit.service import _audit_item, list_audit_events, request_timeline
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_tenant_id, get_current_user
from backend.app.identity.service import get_user_roles
from backend.app.models import AuditLog, User


router = APIRouter(prefix="/api/v1/audit", tags=["Audit"])


def _require_audit_access(db: Session, user: User, tenant_id: UUID) -> None:
    roles = set(get_user_roles(db, user.id, tenant_id))
    if not roles.intersection({"admin", "auditor"}):
        raise HTTPException(status_code=403, detail="Audit role is required")


@router.get("")
def get_audit_events(
    request_id: UUID | None = None,
    actor_id: UUID | None = None,
    event_type: str | None = Query(default=None, max_length=120),
    workflow_id: UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    _require_audit_access(db, current_user, tenant_id)
    if since is not None and until is not None and since > until:
        raise HTTPException(status_code=422, detail="since must not be later than until")
    rows = list_audit_events(
        db,
        tenant_id,
        request_id=request_id,
        actor_id=actor_id,
        event_type=event_type,
        workflow_id=workflow_id,
        since=since,
        until=until,
        limit=limit,
        offset=offset,
    )
    return {"items": [_audit_item(row) for row in rows], "limit": limit, "offset": offset}


@router.get("/events/{event_id}")
def get_audit_event(
    event_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    _require_audit_access(db, current_user, tenant_id)
    row = db.get(AuditLog, event_id)
    if row is None or row.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="Audit event not found")
    return _audit_item(row)


@router.get("/requests/{request_id}/timeline")
def get_request_timeline(
    request_id: UUID,
    current_user: User = Depends(get_current_user),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    _require_audit_access(db, current_user, tenant_id)
    items = request_timeline(db, tenant_id, request_id)
    if not items:
        raise HTTPException(status_code=404, detail="Request timeline not found")
    return {"request_id": str(request_id), "items": items}
