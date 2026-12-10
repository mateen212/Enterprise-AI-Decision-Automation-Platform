from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.api.routes import platform_admin as platform_router
from backend.app.core.config import get_settings
from backend.app.db.base import Base
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_platform_admin
from backend.app.identity.dependencies import get_current_user
from backend.app.identity.security import create_access_token, hash_password
from backend.app.main import app
from backend.app.models import (
    PlatformAdmin,
    PlatformAuditEvent,
    Role,
    Tenant,
    TenantInvitation,
    User,
    UserRole,
)


@pytest.fixture
def platform_client(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    sessions = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with sessions() as db:
        admin = PlatformAdmin(email="operator@example.test", password_hash=hash_password("StrongPassword123!"))
        db.add(admin)
        db.commit()
        db.refresh(admin)
        admin_id = admin.id

    def override_get_db():
        with sessions() as db:
            yield db

    def override_admin():
        with sessions() as db:
            return db.get(PlatformAdmin, admin_id)

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_platform_admin] = override_admin
    monkeypatch.setattr(platform_router, "get_settings", lambda: SimpleNamespace(platform_bootstrap_token="x" * 40))
    with TestClient(app) as client:
        yield client, sessions, admin_id
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def test_platform_bootstrap_is_one_time_and_platform_token_is_not_tenant_token(monkeypatch):
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    sessions = sessionmaker(bind=engine)

    def override_get_db():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(platform_router, "get_settings", lambda: SimpleNamespace(platform_bootstrap_token="b" * 40))
    with TestClient(app) as client:
        payload = {"bootstrap_token": "b" * 40, "email": "root@example.com", "password": "StrongPassword123!"}
        first = client.post("/api/v1/platform/bootstrap", json=payload)
        second = client.post("/api/v1/platform/bootstrap", json=payload)
        assert first.status_code == 201
        assert second.status_code == 409
        profile = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {first.json()['access_token']}"})
        assert profile.status_code == 401
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def test_platform_provisioning_invitation_is_hashed_single_use_and_suspension_invalidates_login(platform_client):
    client, sessions, admin_id = platform_client
    response = client.post("/api/v1/platform/tenants", json={
        "name": "Northwind Procurement",
        "slug": "northwind-procurement",
        "timezone": "Asia/Karachi",
        "locale": "en-PK",
        "first_admin_email": "admin@northwind.example.com",
    })
    assert response.status_code == 201
    data = response.json()
    tenant_id = UUID(data["id"])
    token = data["invitation_token"]
    with sessions() as db:
        invite = db.scalar(select(TenantInvitation).where(TenantInvitation.tenant_id == tenant_id))
        assert invite.token_hash != token
        assert invite.consumed_at is None
        assert db.scalar(select(PlatformAuditEvent).where(PlatformAuditEvent.event_type == "tenant_created_and_admin_invited"))

    accepted = client.post("/api/v1/platform/invitations/accept", json={"token": token, "password": "StrongPassword123!"})
    assert accepted.status_code == 200
    assert client.post("/api/v1/platform/invitations/accept", json={"token": token, "password": "StrongPassword123!"}).status_code == 400
    with sessions() as db:
        user = db.get(User, UUID(accepted.json()["user_id"]))
        roles = db.scalars(select(Role.name).join(UserRole).where(UserRole.user_id == user.id)).all()
        assert "admin" in roles
    login = client.post("/api/v1/auth/login", json={
        "tenant_id": str(tenant_id), "email": "admin@northwind.example.com", "password": "StrongPassword123!",
    })
    assert login.status_code == 200
    assert client.post(f"/api/v1/platform/tenants/{tenant_id}/suspend").status_code == 200
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {login.json()['access_token']}"}).status_code == 401
    assert client.post(f"/api/v1/platform/tenants/{tenant_id}/activate").status_code == 200


def test_platform_management_requires_platform_credentials():
    response = TestClient(app).get("/api/v1/platform/tenants")
    assert response.status_code == 401


def test_tenant_admin_invites_users_assigns_roles_and_prevents_self_role_change(monkeypatch):
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    sessions = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with sessions() as db:
        tenant = Tenant(name="Tenant H", slug="tenant-h")
        db.add(tenant)
        db.flush()
        admin = User(tenant_id=tenant.id, email="admin@example.com", password_hash=hash_password("StrongPassword123!"))
        db.add(admin)
        db.flush()
        admin_role = db.scalar(select(Role).where(Role.name == "admin")) or Role(name="admin")
        db.add(admin_role)
        db.flush()
        db.add(UserRole(tenant_id=tenant.id, user_id=admin.id, role_id=admin_role.id))
        db.commit()
        tenant_id, admin_id = tenant.id, admin.id

    def override_get_db():
        with sessions() as db:
            yield db

    def override_admin():
        with sessions() as db:
            return db.get(User, admin_id)

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_admin
    with TestClient(app) as client:
        organization = client.get("/api/v1/admin/organization")
        assert organization.status_code == 200
        updated_org = client.patch("/api/v1/admin/organization", json={
            "name": "Tenant H Procurement", "timezone": "Asia/Karachi", "locale": "en-PK",
        })
        assert updated_org.status_code == 200
        assert updated_org.json()["slug"] == "tenant-h"
        invited = client.post("/api/v1/admin/users/invitations", json={
            "email": "approver@example.com", "role": "approver",
        })
        assert invited.status_code == 201
        invitation_token = invited.json()["invitation_token"]
        with sessions() as db:
            row = db.scalar(select(TenantInvitation).where(TenantInvitation.email == "approver@example.com"))
            assert row.token_hash != invitation_token
        accepted = client.post("/api/v1/admin/users/invitations/accept", json={
            "token": invitation_token, "password": "StrongPassword123!",
        })
        assert accepted.status_code == 200, accepted.text
        assert client.post("/api/v1/admin/users/invitations/accept", json={
            "token": invitation_token, "password": "StrongPassword123!",
        }).status_code == 400
        user_id = accepted.json()["id"]
        changed = client.put(f"/api/v1/admin/users/{user_id}/roles", json={"roles": ["decision_evaluator"]})
        assert changed.status_code == 200
        self_change = client.put(f"/api/v1/admin/users/{admin_id}/roles", json={"roles": ["approver"]})
        assert self_change.status_code == 409
        suspended = client.patch(f"/api/v1/admin/users/{user_id}/status", json={"status": "suspended"})
        assert suspended.status_code == 200
        assert client.get("/api/v1/admin/users").status_code == 200
        with sessions() as db:
            user = db.scalar(select(User).where(User.id == UUID(user_id), User.tenant_id == tenant_id))
            assert user.status == "suspended"
            assert db.scalar(select(PlatformAuditEvent.id)) is None
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()
