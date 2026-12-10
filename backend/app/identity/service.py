from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session
import re

from backend.app.identity.security import (
    create_access_token,
    hash_password,
    verify_password,
)
from backend.app.models import Role, Tenant, User, UserRole


def get_or_create_role(db: Session, role_name: str) -> Role:
    role = db.scalar(
        select(Role).where(Role.name == role_name)
    )

    if role is None:
        if db.bind.dialect.name == "postgresql":
            statement = (
                pg_insert(Role)
                .values(name=role_name)
                .on_conflict_do_nothing(
                    index_elements=["name"]
                )
            )
            db.execute(statement)
        else:
            db.add(Role(name=role_name))
            db.flush()

        role = db.scalar(
            select(Role).where(Role.name == role_name)
        )

    return role


def get_user_roles(db: Session, user_id, tenant_id) -> list[str]:
    statement = (
        select(Role.name)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(
            UserRole.user_id == user_id,
            UserRole.tenant_id == tenant_id,
        )
        .order_by(Role.name)
    )

    return list(db.scalars(statement).all())


def register_tenant_admin(
    db: Session,
    tenant_name: str,
    email: str,
    password: str,
):
    slug = re.sub(r"[^a-z0-9]+", "-", tenant_name.strip().lower()).strip("-")[:70]
    tenant = Tenant(
        name=tenant_name.strip(),
        slug=slug or "tenant",
        status="active",
    )

    db.add(tenant)
    db.flush()

    user = User(
        tenant_id=tenant.id,
        email=email.strip().lower(),
        password_hash=hash_password(password),
        status="active",
    )

    db.add(user)
    db.flush()

    admin_role = get_or_create_role(db, "admin")

    db.add(
        UserRole(
            tenant_id=tenant.id,
            user_id=user.id,
            role_id=admin_role.id,
        )
    )

    db.commit()
    db.refresh(user)

    return user


def authenticate_user(
    db: Session,
    tenant_id,
    email: str,
    password: str,
):
    statement = (
        select(User)
        .join(Tenant, Tenant.id == User.tenant_id)
        .where(
            User.tenant_id == tenant_id,
            User.email == email.strip().lower(),
            User.status == "active",
            Tenant.status == "active",
        )
    )

    user = db.scalar(statement)

    if user is None:
        return None

    if not verify_password(password, user.password_hash):
        return None

    return user


def issue_user_token(user: User):
    return create_access_token(user.id)
