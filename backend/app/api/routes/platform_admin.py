from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
import re
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_platform_admin
from backend.app.identity.security import (
    create_platform_access_token,
    hash_password,
    verify_password,
)
from backend.app.models import (
    PlatformAdmin,
    PlatformAuditEvent,
    Role,
    Tenant,
    TenantInvitation,
    User,
    UserRole,
)


router = APIRouter(prefix="/api/v1/platform", tags=["Platform Administration"])


class BootstrapRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bootstrap_token: str = Field(min_length=32, max_length=512)
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)


class PlatformLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class TenantCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=200)
    slug: str | None = Field(default=None, min_length=2, max_length=80, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    timezone: str = Field(default="UTC", min_length=1, max_length=80)
    locale: str = Field(default="en", min_length=2, max_length=20)
    first_admin_email: EmailStr


class InvitationAccept(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=32, max_length=256)
    password: str = Field(min_length=12, max_length=128)


def _audit(db: Session, actor_id: UUID | None, event: str, tenant_id: UUID | None, entity_id: UUID | None):
    db.add(PlatformAuditEvent(
        actor_admin_id=actor_id,
        tenant_id=tenant_id,
        event_type=event,
        entity_id=entity_id,
        metadata_json={"source": "platform_admin_api"},
    ))


def _platform_auth(admin: PlatformAdmin) -> dict:
    token, expires_in = create_platform_access_token(admin.id)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "admin": {"id": str(admin.id), "email": admin.email},
    }


@router.post("/bootstrap", status_code=status.HTTP_201_CREATED)
def bootstrap_platform_admin(body: BootstrapRequest, db: Session = Depends(get_db)):
    configured = get_settings().platform_bootstrap_token
    if not configured or not hmac.compare_digest(body.bootstrap_token, configured):
        raise HTTPException(status_code=403, detail="Platform bootstrap is unavailable")
    if db.scalar(select(PlatformAdmin.id).where(PlatformAdmin.bootstrap_key == "initial").limit(1)) is not None:
        raise HTTPException(status_code=409, detail="Platform bootstrap is already complete")
    admin = PlatformAdmin(
        email=str(body.email).lower(),
        password_hash=hash_password(body.password),
        bootstrap_key="initial",
    )
    db.add(admin)
    db.flush()
    _audit(db, admin.id, "platform_admin_bootstrapped", None, admin.id)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="Platform bootstrap conflict") from error
    db.refresh(admin)
    return _platform_auth(admin)


@router.post("/login")
def platform_login(body: PlatformLogin, db: Session = Depends(get_db)):
    admin = db.scalar(select(PlatformAdmin).where(
        func.lower(PlatformAdmin.email) == str(body.email).lower(),
        PlatformAdmin.status == "active",
    ))
    if admin is None or not verify_password(body.password, admin.password_hash):
        raise HTTPException(status_code=401, detail="Invalid platform credentials")
    return _platform_auth(admin)


@router.get("/me")
def platform_me(admin: PlatformAdmin = Depends(get_current_platform_admin)):
    return {"id": str(admin.id), "email": admin.email, "status": admin.status}


@router.get("/tenants")
def list_tenants(
    admin: PlatformAdmin = Depends(get_current_platform_admin),
    db: Session = Depends(get_db),
):
    tenants = db.scalars(select(Tenant).order_by(Tenant.created_at.desc(), Tenant.id)).all()
    result = []
    for t in tenants:
        admin_count = db.scalar(
            select(func.count()).select_from(User)
            .join(UserRole, (UserRole.user_id == User.id) & (UserRole.tenant_id == User.tenant_id))
            .join(Role, Role.id == UserRole.role_id)
            .where(User.tenant_id == t.id, Role.name == "admin")
        ) or 0
        result.append({
        "id": str(t.id), "name": t.name, "slug": t.slug, "status": t.status,
        "timezone": t.timezone, "locale": t.locale, "created_at": t.created_at,
        "provisioning_status": "admin_active" if admin_count else "awaiting_first_admin",
        })
    return result


@router.get("/audit")
def list_platform_audit(
    limit: int = 50,
    admin: PlatformAdmin = Depends(get_current_platform_admin),
    db: Session = Depends(get_db),
):
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    rows = db.scalars(select(PlatformAuditEvent).order_by(
        PlatformAuditEvent.created_at.desc(), PlatformAuditEvent.id.desc()
    ).limit(limit)).all()
    return [{
        "id": str(row.id), "actor_admin_id": str(row.actor_admin_id) if row.actor_admin_id else None,
        "tenant_id": str(row.tenant_id) if row.tenant_id else None,
        "event_type": row.event_type, "entity_id": str(row.entity_id) if row.entity_id else None,
        "created_at": row.created_at,
    } for row in rows]


@router.post("/tenants", status_code=status.HTTP_201_CREATED)
def create_tenant(
    body: TenantCreate,
    admin: PlatformAdmin = Depends(get_current_platform_admin),
    db: Session = Depends(get_db),
):
    slug = body.slug or re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-")[:80]
    if len(slug) < 2:
        raise HTTPException(status_code=422, detail="Tenant name must produce a valid slug")
    tenant = Tenant(name=body.name.strip(), slug=slug, timezone=body.timezone, locale=body.locale, status="active")
    db.add(tenant)
    db.flush()
    token = secrets.token_urlsafe(32)
    invite = TenantInvitation(
        tenant_id=tenant.id,
        email=str(body.first_admin_email).lower(),
        role_name="admin",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        invited_by_platform_admin_id=admin.id,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=48),
    )
    db.add(invite)
    _audit(db, admin.id, "tenant_created_and_admin_invited", tenant.id, tenant.id)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="Tenant slug or invitation conflicts") from error
    return {
        "id": str(tenant.id), "name": tenant.name, "slug": tenant.slug,
        "status": tenant.status, "provisioning_status": "awaiting_first_admin",
        "first_admin_email": invite.email,
        "invitation_token": token,
        "invitation_expires_at": invite.expires_at,
    }


@router.post("/tenants/{tenant_id}/suspend")
def suspend_tenant(
    tenant_id: UUID,
    admin: PlatformAdmin = Depends(get_current_platform_admin),
    db: Session = Depends(get_db),
):
    return _set_tenant_status(tenant_id, "suspended", admin, db)


@router.post("/tenants/{tenant_id}/activate")
def activate_tenant(
    tenant_id: UUID,
    admin: PlatformAdmin = Depends(get_current_platform_admin),
    db: Session = Depends(get_db),
):
    return _set_tenant_status(tenant_id, "active", admin, db)


def _set_tenant_status(tenant_id: UUID, value: str, admin: PlatformAdmin, db: Session):
    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    tenant.status = value
    _audit(db, admin.id, f"tenant_{value}", tenant.id, tenant.id)
    db.commit()
    return {"id": str(tenant.id), "status": tenant.status}


@router.post("/invitations/accept")
def accept_tenant_admin_invitation(
    body: InvitationAccept,
    db: Session = Depends(get_db),
):
    token_hash = hashlib.sha256(body.token.encode()).hexdigest()
    invite = db.scalar(select(TenantInvitation).where(TenantInvitation.token_hash == token_hash).with_for_update())
    now = datetime.now(timezone.utc)
    expires_at = invite.expires_at if invite is not None else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if invite is None or invite.consumed_at is not None or expires_at <= now:
        raise HTTPException(status_code=400, detail="Invitation is invalid or expired")
    tenant = db.get(Tenant, invite.tenant_id)
    if tenant is None or tenant.status != "active":
        raise HTTPException(status_code=403, detail="Tenant is unavailable")
    user = User(tenant_id=tenant.id, email=invite.email, password_hash=hash_password(body.password), status="active")
    db.add(user)
    db.flush()
    role = db.scalar(select(Role).where(Role.name == invite.role_name))
    if role is None:
        role = Role(name=invite.role_name)
        db.add(role)
        db.flush()
    db.add(UserRole(tenant_id=tenant.id, user_id=user.id, role_id=role.id))
    invite.consumed_at = now
    _audit(db, None, "tenant_first_admin_invitation_accepted", tenant.id, user.id)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="An account already exists for this invitation") from error
    return {"tenant_id": str(tenant.id), "user_id": str(user.id), "email": user.email, "status": user.status}
