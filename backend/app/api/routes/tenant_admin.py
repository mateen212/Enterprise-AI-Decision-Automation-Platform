from datetime import datetime, timedelta, timezone
import hashlib
import secrets
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.audit.service import append_audit_event
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_tenant_id, get_current_user, require_roles
from backend.app.identity.service import get_or_create_role
from backend.app.identity.security import hash_password
from backend.app.api.routes.platform_admin import InvitationAccept
from backend.app.models import Role, Tenant, TenantInvitation, User, UserRole


router = APIRouter(prefix="/api/v1/admin", tags=["Tenant Administration"])
ALLOWED_TENANT_ROLES = {
    "admin", "approver", "decision_evaluator", "auditor",
    "model_reviewer", "model_approver", "employee",
}


class UserInvite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    role: str = Field(pattern=r"^(admin|approver|decision_evaluator|auditor|model_reviewer|model_approver|employee)$")


class UserStatusChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(pattern=r"^(active|suspended)$")


class UserRoleChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roles: list[str] = Field(min_length=1, max_length=7)


class OrganizationSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=200)
    timezone: str = Field(min_length=1, max_length=80)
    locale: str = Field(min_length=2, max_length=20)


def _audit(db, tenant_id, actor_id, entity_id, event_type, metadata=None):
    append_audit_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        entity_type="user",
        entity_id=entity_id,
        event_type=event_type,
        source="tenant_admin_api",
        metadata=metadata or {},
        outcome="success",
    )


@router.get("/organization")
def get_organization(
    actor: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    return {"id": str(tenant.id), "name": tenant.name, "slug": tenant.slug,
            "status": tenant.status, "timezone": tenant.timezone, "locale": tenant.locale}


@router.patch("/organization")
def update_organization(
    body: OrganizationSettings,
    actor: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    tenant.name = body.name.strip()
    tenant.timezone = body.timezone.strip()
    tenant.locale = body.locale.strip()
    _audit(db, tenant_id, actor.id, tenant.id, "tenant_organization_settings_updated", {"status": "updated"})
    db.commit()
    return {"id": str(tenant.id), "name": tenant.name, "slug": tenant.slug,
            "timezone": tenant.timezone, "locale": tenant.locale}


@router.get("/users")
def list_tenant_users(
    actor: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    users = db.scalars(select(User).where(User.tenant_id == tenant_id).order_by(User.email)).all()
    return [{
        "id": str(user.id), "email": user.email, "status": user.status,
        "roles": list(db.scalars(
            select(Role.name).join(UserRole, UserRole.role_id == Role.id).where(
                UserRole.tenant_id == tenant_id, UserRole.user_id == user.id,
            ).order_by(Role.name)
        ).all()),
        "created_at": user.created_at,
    } for user in users]


@router.post("/users/invitations", status_code=201)
def invite_tenant_user(
    body: UserInvite,
    actor: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    email = str(body.email).lower()
    if db.scalar(select(User.id).where(User.tenant_id == tenant_id, func.lower(User.email) == email)):
        raise HTTPException(status_code=409, detail="An account already exists for this tenant and email")
    now = datetime.now(timezone.utc)
    pending = db.scalars(select(TenantInvitation).where(
        TenantInvitation.tenant_id == tenant_id,
        func.lower(TenantInvitation.email) == email,
        TenantInvitation.consumed_at.is_(None),
    )).all()
    for old in pending:
        old.consumed_at = now
    token = secrets.token_urlsafe(32)
    invitation = TenantInvitation(
        tenant_id=tenant_id,
        email=email,
        role_name=body.role,
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        invited_by_user_id=actor.id,
        expires_at=now + timedelta(hours=48),
    )
    db.add(invitation)
    db.flush()
    _audit(db, tenant_id, actor.id, invitation.id, "tenant_user_invited", {"status": "pending"})
    db.commit()
    return {
        "id": str(invitation.id), "email": invitation.email, "role": invitation.role_name,
        "expires_at": invitation.expires_at, "invitation_token": token,
    }


@router.get("/users/invitations")
def list_tenant_invitations(
    actor: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    rows = db.scalars(select(TenantInvitation).where(
        TenantInvitation.tenant_id == tenant_id,
    ).order_by(TenantInvitation.created_at.desc())).all()
    return [{
        "id": str(row.id), "email": row.email, "role": row.role_name,
        "expires_at": row.expires_at, "consumed": row.consumed_at is not None,
    } for row in rows]


@router.patch("/users/{user_id}/status")
def change_tenant_user_status(
    user_id: UUID,
    body: UserStatusChange,
    actor: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    user = db.scalar(select(User).where(User.id == user_id, User.tenant_id == tenant_id).with_for_update())
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.id == actor.id and body.status == "suspended":
        raise HTTPException(status_code=409, detail="Administrators cannot suspend their own account")
    if user.status == "active" and body.status == "suspended" and _has_role(db, tenant_id, user.id, "admin"):
        if _active_admin_count(db, tenant_id, excluding=user.id) == 0:
            raise HTTPException(status_code=409, detail="The last active tenant administrator cannot be suspended")
    user.status = body.status
    _audit(db, tenant_id, actor.id, user.id, f"tenant_user_{body.status}", {"status": body.status})
    db.commit()
    return {"id": str(user.id), "status": user.status}


@router.put("/users/{user_id}/roles")
def replace_tenant_user_roles(
    user_id: UUID,
    body: UserRoleChange,
    actor: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    requested = set(body.roles)
    if len(requested) != len(body.roles) or not requested.issubset(ALLOWED_TENANT_ROLES):
        raise HTTPException(status_code=422, detail="Roles contain duplicates or unsupported values")
    if user_id == actor.id:
        raise HTTPException(status_code=409, detail="Administrators cannot change their own roles")
    user = db.scalar(select(User).where(User.id == user_id, User.tenant_id == tenant_id).with_for_update())
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    existing = set(db.scalars(
        select(Role.name).join(UserRole, UserRole.role_id == Role.id).where(
            UserRole.tenant_id == tenant_id, UserRole.user_id == user_id,
        )
    ).all())
    if "admin" in existing and "admin" not in requested and user.status == "active":
        if _active_admin_count(db, tenant_id, excluding=user.id) == 0:
            raise HTTPException(status_code=409, detail="The last active tenant administrator cannot lose admin role")
    db.execute(UserRole.__table__.delete().where(UserRole.tenant_id == tenant_id, UserRole.user_id == user_id))
    for role_name in sorted(requested):
        role = get_or_create_role(db, role_name)
        db.add(UserRole(tenant_id=tenant_id, user_id=user.id, role_id=role.id))
    _audit(db, tenant_id, actor.id, user.id, "tenant_user_roles_replaced", {"status": "updated"})
    db.commit()
    return {"user_id": str(user.id), "roles": sorted(requested)}


@router.post("/users/invitations/accept")
def accept_tenant_user_invitation(body: InvitationAccept, db: Session = Depends(get_db)):
    token_hash = hashlib.sha256(body.token.encode()).hexdigest()
    invitation = db.scalar(select(TenantInvitation).where(
        TenantInvitation.token_hash == token_hash,
    ).with_for_update())
    now = datetime.now(timezone.utc)
    expires = invitation.expires_at if invitation else None
    if expires is not None and expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if invitation is None or invitation.consumed_at is not None or expires <= now:
        raise HTTPException(status_code=400, detail="Invitation is invalid or expired")
    if invitation.invited_by_user_id is None:
        raise HTTPException(status_code=400, detail="This invitation must be accepted through platform onboarding")
    tenant = db.get(Tenant, invitation.tenant_id)
    if tenant is None or tenant.status != "active":
        raise HTTPException(status_code=403, detail="Tenant is unavailable")
    user = User(
        tenant_id=tenant.id,
        email=invitation.email,
        password_hash=hash_password(body.password),
        status="active",
    )
    db.add(user)
    db.flush()
    role = get_or_create_role(db, invitation.role_name)
    db.add(UserRole(tenant_id=tenant.id, user_id=user.id, role_id=role.id))
    invitation.consumed_at = now
    _audit(db, tenant.id, None, user.id, "tenant_user_invitation_accepted", {"status": "active"})
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="An account already exists for this invitation") from error
    return {"id": str(user.id), "tenant_id": str(tenant.id), "email": user.email, "status": user.status}


def _has_role(db: Session, tenant_id: UUID, user_id: UUID, role_name: str) -> bool:
    return db.scalar(select(UserRole.user_id).join(Role, Role.id == UserRole.role_id).where(
        UserRole.tenant_id == tenant_id, UserRole.user_id == user_id, Role.name == role_name,
    ).limit(1)) is not None


def _active_admin_count(db: Session, tenant_id: UUID, excluding: UUID | None = None) -> int:
    statement = select(func.count()).select_from(User).join(
        UserRole, (UserRole.user_id == User.id) & (UserRole.tenant_id == User.tenant_id)
    ).join(Role, Role.id == UserRole.role_id).where(
        User.tenant_id == tenant_id, User.status == "active", Role.name == "admin",
    )
    if excluding is not None:
        statement = statement.where(User.id != excluding)
    return db.scalar(statement) or 0
