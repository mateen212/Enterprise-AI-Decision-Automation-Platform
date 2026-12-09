from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.app.identity.router as identity_router
import backend.app.identity.service as identity_service
from backend.app.core.config import get_settings
from backend.app.db.base import Base
from backend.app.db.session import get_db
from backend.app.db.tenant_repository import delete_business_request
from backend.app.main import app
from backend.app.models import (
    AuditLog,
    BusinessRequest,
    RequestAttachment,
    RequestStatus,
    Role,
    Tenant,
    User,
    UserRole,
)


@pytest.fixture
def security_db(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
    )

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(
        identity_router,
        "get_settings",
        lambda: SimpleNamespace(allow_tenant_registration=True),
    )
    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as client:
        yield client, SessionLocal

    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def register(client, name, email):
    return client.post(
        "/api/v1/auth/register",
        json={
            "tenant_name": name,
            "email": email,
            "password": "StrongPassword123!",
        },
    )


def auth_headers(result):
    return {
        "Authorization": f"Bearer {result.json()['access_token']}"
    }


def test_tenant_cannot_read_modify_delete_or_attach_cross_tenant(
    security_db,
):
    client, SessionLocal = security_db
    tenant_a = register(client, "Tenant A", "a@example.com")
    tenant_b = register(client, "Tenant B", "b@example.com")
    assert tenant_a.status_code == 201
    assert tenant_b.status_code == 201

    db = SessionLocal()
    tenant_b_id = UUID(tenant_b.json()["user"]["tenant_id"])
    tenant_b_user = UUID(tenant_b.json()["user"]["id"])
    foreign_request = BusinessRequest(
        tenant_id=tenant_b_id,
        submitted_by=tenant_b_user,
        request_type="purchase",
        status="submitted",
        payload={"amount": 100},
    )
    db.add(foreign_request)
    db.flush()
    foreign_attachment = RequestAttachment(
        tenant_id=tenant_b_id,
        request_id=foreign_request.id,
        storage_key="tenant-b/private.txt",
        content_type="text/plain",
    )
    db.add(foreign_attachment)
    db.commit()

    headers = auth_headers(tenant_a)
    request_id = str(foreign_request.id)
    attachment_id = str(foreign_attachment.id)

    assert client.get(
        f"/api/v1/requests/{request_id}",
        headers=headers,
    ).status_code == 404
    assert client.patch(
        f"/api/v1/requests/{request_id}",
        params={"status_value": "approved"},
        headers=headers,
    ).status_code == 404
    assert client.delete(
        f"/api/v1/requests/{request_id}",
        headers=headers,
    ).status_code == 404
    assert client.get(
        f"/api/v1/requests/{request_id}/attachments/{attachment_id}",
        headers=headers,
    ).status_code == 404
    assert client.get(
        f"/api/v1/users/{tenant_b_user}",
        headers=headers,
    ).status_code == 404

    db.close()


def test_user_cannot_self_assign_admin_and_insufficient_role_gets_403(
    security_db,
):
    client, SessionLocal = security_db
    employee = register(client, "Employees", "employee@example.com")
    registration = employee.json()

    db = SessionLocal()
    user_id = UUID(registration["user"]["id"])
    tenant_id = UUID(registration["user"]["tenant_id"])
    db.query(UserRole).filter(
        UserRole.user_id == user_id,
        UserRole.tenant_id == tenant_id,
    ).delete()
    db.add(Role(name="employee"))
    db.commit()
    db.close()

    result = client.post(
        "/api/v1/auth/register",
        json={
            "tenant_name": "Role Test",
            "email": "employee2@example.com",
            "password": "StrongPassword123!",
            "roles": ["superadmin"],
            "tenant_id": str(uuid4()),
        },
    )

    assert result.status_code == 201
    assert result.json()["user"]["tenant_id"] != tenant_id
    assert "superadmin" not in client.get(
        "/api/v1/auth/me",
        headers=auth_headers(result),
    ).json()["roles"]

    denied = client.delete(
        f"/api/v1/requests/{uuid4()}",
        headers=auth_headers(employee),
    )
    assert denied.status_code == 403


def test_disabled_user_and_tenant_lose_existing_tokens(security_db):
    client, SessionLocal = security_db
    registration = register(client, "Disabled Corp", "disabled@example.com")
    assert registration.status_code == 201
    headers = auth_headers(registration)

    db = SessionLocal()
    user = db.query(User).filter(
        User.id == UUID(registration.json()["user"]["id"])
    ).one()
    user.status = "disabled"
    db.commit()
    login_disabled = client.post(
        "/api/v1/auth/login",
        json={
            "tenant_id": str(user.tenant_id),
            "email": user.email,
            "password": "StrongPassword123!",
        },
    )
    assert login_disabled.status_code == 401
    assert client.get(
        "/api/v1/auth/me",
        headers=headers,
    ).status_code == 401

    user.status = "active"
    tenant = db.query(Tenant).filter(Tenant.id == user.tenant_id).one()
    tenant.status = "disabled"
    db.commit()
    login_disabled_tenant = client.post(
        "/api/v1/auth/login",
        json={
            "tenant_id": str(tenant.id),
            "email": user.email,
            "password": "StrongPassword123!",
        },
    )
    assert login_disabled_tenant.status_code == 401
    assert client.get(
        "/api/v1/auth/me",
        headers=headers,
    ).status_code == 401
    db.close()


def test_expired_and_invalid_jwts_are_rejected(security_db):
    client, _ = security_db
    settings = get_settings()
    now = datetime.now(timezone.utc)

    expired = jwt.encode(
        {
            "sub": str(uuid4()),
            "iat": now - timedelta(minutes=40),
            "exp": now - timedelta(minutes=10),
            "type": "access",
        },
        settings.jwt_secret_key,
        algorithm="HS256",
    )

    assert client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {expired}"},
    ).status_code == 401

    assert client.get(
        "/api/v1/auth/me",
        headers={"Authorization": "Bearer invalid-token"},
    ).status_code == 401

    wrong_secret = jwt.encode(
        {
            "sub": str(uuid4()),
            "iat": now,
            "exp": now + timedelta(minutes=30),
            "type": "access",
        },
        "incorrect-secret-that-is-not-the-configured-secret",
        algorithm="HS256",
    )
    assert client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {wrong_secret}"},
    ).status_code == 401


def test_registration_disabled_and_failed_registration_is_atomic(
    security_db,
    monkeypatch,
):
    client, SessionLocal = security_db

    monkeypatch.setattr(
        identity_router,
        "get_settings",
        lambda: SimpleNamespace(allow_tenant_registration=False),
    )
    disabled = register(client, "Disabled", "disabled@example.com")
    assert disabled.status_code == 403

    monkeypatch.setattr(
        identity_router,
        "get_settings",
        lambda: SimpleNamespace(allow_tenant_registration=True),
    )
    monkeypatch.setattr(
        identity_service,
        "hash_password",
        lambda password: (_ for _ in ()).throw(
            IntegrityError("INSERT", {}, Exception("forced"))
        ),
    )

    db = SessionLocal()
    before_tenants = db.query(Tenant).count()
    before_users = db.query(User).count()
    db.close()

    failed = register(client, "Rollback", "rollback@example.com")
    assert failed.status_code == 409

    db = SessionLocal()
    assert db.query(Tenant).count() == before_tenants
    assert db.query(User).count() == before_users
    db.close()


def test_duplicate_email_rules(security_db):
    client, SessionLocal = security_db
    first = register(client, "First Tenant", "same@example.com")
    second = register(client, "Second Tenant", "same@example.com")

    assert first.status_code == 201
    assert second.status_code == 201

    db = SessionLocal()
    tenant_id = UUID(first.json()["user"]["tenant_id"])
    duplicate = User(
        tenant_id=tenant_id,
        email="same@example.com",
        password_hash="not-a-real-password",
        status="active",
    )
    db.add(duplicate)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    db.close()


def test_request_status_transitions_are_validated(security_db):
    client, SessionLocal = security_db
    registration = register(client, "Status Tenant", "status@example.com")
    db = SessionLocal()
    user_id = UUID(registration.json()["user"]["id"])
    tenant_id = UUID(registration.json()["user"]["tenant_id"])
    request = BusinessRequest(
        tenant_id=tenant_id,
        submitted_by=user_id,
        request_type="purchase",
        status=RequestStatus.SUBMITTED.value,
        payload={},
    )
    db.add(request)
    db.commit()
    request_id = str(request.id)
    db.close()

    headers = auth_headers(registration)
    invalid = client.patch(
        f"/api/v1/requests/{request_id}",
        params={"status_value": RequestStatus.COMPLETED.value},
        headers=headers,
    )
    assert invalid.status_code == 409

    valid = client.patch(
        f"/api/v1/requests/{request_id}",
        params={"status_value": RequestStatus.IN_REVIEW.value},
        headers=headers,
    )
    assert valid.status_code == 200
    assert valid.json()["status"] == RequestStatus.IN_REVIEW.value

    next_valid = client.patch(
        f"/api/v1/requests/{request_id}",
        params={"status_value": RequestStatus.APPROVED.value},
        headers=headers,
    )
    assert next_valid.status_code == 200

    unknown = client.patch(
        f"/api/v1/requests/{request_id}",
        params={"status_value": "not_a_status"},
        headers=headers,
    )
    assert unknown.status_code == 422


def test_request_deletion_writes_tenant_scoped_audit(security_db):
    client, SessionLocal = security_db
    registration = register(client, "Audit Tenant", "audit@example.com")
    db = SessionLocal()
    user_id = UUID(registration.json()["user"]["id"])
    tenant_id = UUID(registration.json()["user"]["tenant_id"])
    request = BusinessRequest(
        tenant_id=tenant_id,
        submitted_by=user_id,
        request_type="purchase",
        status=RequestStatus.SUBMITTED.value,
        payload={},
    )
    db.add(request)
    db.commit()
    request_id = request.id
    db.close()

    response = client.delete(
        f"/api/v1/requests/{request_id}",
        headers=auth_headers(registration),
    )
    assert response.status_code == 200

    db = SessionLocal()
    assert db.get(BusinessRequest, request_id) is None
    audit = db.query(AuditLog).filter(
        AuditLog.entity_id == request_id,
    ).one()
    assert audit.tenant_id == tenant_id
    assert audit.actor_user_id == user_id
    assert audit.entity_type == "business_request"
    assert audit.action == "deleted"
    assert audit.created_at is not None
    db.close()


def test_request_delete_rolls_back_if_delete_fails(security_db):
    _, SessionLocal = security_db
    db = SessionLocal()
    tenant = Tenant(name="Rollback Audit Tenant", status="active")
    db.add(tenant)
    db.flush()
    user = User(
        tenant_id=tenant.id,
        email="rollback-audit@example.com",
        password_hash="test-hash",
        status="active",
    )
    db.add(user)
    db.flush()
    request = BusinessRequest(
        tenant_id=tenant.id,
        submitted_by=user.id,
        request_type="purchase",
        status=RequestStatus.SUBMITTED.value,
        payload={},
    )
    db.add(request)
    db.commit()

    request_id = request.id
    tenant_id = tenant.id
    user_id = user.id

    def fail_when_request_is_deleted(session, flush_context, instances):
        if any(isinstance(record, BusinessRequest) for record in session.deleted):
            raise IntegrityError(
                "DELETE business request",
                {},
                RuntimeError("forced delete failure"),
            )

    event.listen(
        SessionLocal.class_,
        "before_flush",
        fail_when_request_is_deleted,
    )
    try:
        with pytest.raises(IntegrityError):
            delete_business_request(
                db,
                tenant_id,
                request_id,
                user_id,
            )
    finally:
        event.remove(
            SessionLocal.class_,
            "before_flush",
            fail_when_request_is_deleted,
        )
        db.close()

    db = SessionLocal()
    assert db.get(BusinessRequest, request_id) is not None
    assert db.query(AuditLog).filter(
        AuditLog.entity_id == request_id,
    ).count() == 0
    db.close()
