import pytest
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.db.base import Base
from backend.app.db.session import get_db
from backend.app.main import app
import backend.app.models  # noqa: F401
from backend.app.core.config import Settings
from backend.app.core.jwt_secret import generate_jwt_secret
from backend.app.identity import router as identity_router


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(
        identity_router,
        "get_settings",
        lambda: SimpleNamespace(allow_tenant_registration=True),
    )
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    Base.metadata.create_all(bind=engine)

    TestingSessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
    )

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def register_company(client, tenant_name, email, password):
    return client.post(
        "/api/v1/auth/register",
        json={
            "tenant_name": tenant_name,
            "email": email,
            "password": password,
        },
    )


def test_register_and_authenticated_profile(client):
    response = register_company(
        client,
        "Company Alpha",
        "admin@example.com",
        "StrongPassword123!",
    )

    assert response.status_code == 201

    result = response.json()

    assert result["user"]["email"] == "admin@example.com"
    assert result["user"]["status"] == "active"
    assert result["token_type"] == "bearer"

    token = result["access_token"]

    profile = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert profile.status_code == 200

    profile_data = profile.json()

    assert profile_data["tenant_id"] == result["user"]["tenant_id"]
    assert profile_data["id"] == result["user"]["id"]
    assert "admin" in profile_data["roles"]


def test_authenticated_tenant_can_submit_all_six_request_categories(client):
    registration = register_company(
        client,
        "Six Category Intake",
        "six-category@example.com",
        "StrongPassword123!",
    )
    headers = {"Authorization": f"Bearer {registration.json()['access_token']}"}
    categories = {
        "purchase_request": ("purchase_request", {}),
        "customer complaint": (
            "customer_complaint",
            {"customer_reference": "customer-1", "product_or_service": "widget"},
        ),
        "financial_transaction": (
            "financial_transaction",
            {"transaction_reference": "txn-1", "counterparty": "supplier"},
        ),
        "employee_request": (
            "employee_request",
            {"request_kind": "leave", "start_date": "2026-12-20", "end_date": "2026-12-21"},
        ),
        "vendor_invoice": (
            "vendor_invoice",
            {"vendor_id": "vendor-1", "invoice_number": "INV-1", "invoice_date": "2026-12-01"},
        ),
        "operational_issue": (
            "operational_issue",
            {"affected_service": "api", "severity": "medium"},
        ),
    }

    for request_type, (expected_type, details) in categories.items():
        response = client.post(
            "/api/v1/requests",
            headers=headers,
            json={
                "request_type": request_type,
                "payload": {
                    "title": f"Synthetic {expected_type}",
                    "description": "Synthetic intake acceptance record",
                    **({"amount": 125.50, "currency": "usd"}
                       if expected_type in {"purchase_request", "financial_transaction", "vendor_invoice"}
                       else {}),
                    **({"category_details": details} if details else {}),
                },
            },
        )
        assert response.status_code == 201, response.text
        assert response.json()["request_type"] == expected_type
        assert response.json()["status"] == "submitted"
        assert response.json()["workflow_support"] == (
            "purchase_request" if expected_type == "purchase_request" else
            "manual_complaint_triage" if expected_type == "customer_complaint" else
            "manual_financial_review" if expected_type == "financial_transaction" else
            "manual_employee_review" if expected_type == "employee_request" else
            "manual_invoice_review" if expected_type == "vendor_invoice" else
            "manual_incident_review" if expected_type == "operational_issue" else "intake_only"
        )

    listed = client.get("/api/v1/dashboard/requests", headers=headers)
    assert listed.status_code == 200
    assert {row["request_type"] for row in listed.json()["items"]} == set(
        {request_type for request_type, _ in categories.values()}
    )


def test_login_requires_correct_tenant_and_password(client):
    registration = register_company(
        client,
        "Company Beta",
        "user@example.com",
        "StrongPassword123!",
    )

    tenant_id = registration.json()["user"]["tenant_id"]

    login = client.post(
        "/api/v1/auth/login",
        json={
            "tenant_id": tenant_id,
            "email": "user@example.com",
            "password": "StrongPassword123!",
        },
    )

    assert login.status_code == 200

    invalid_login = client.post(
        "/api/v1/auth/login",
        json={
            "tenant_id": tenant_id,
            "email": "user@example.com",
            "password": "WrongPassword123!",
        },
    )

    assert invalid_login.status_code == 401


def test_authenticated_user_can_change_password(client):
    registration = register_company(
        client,
        "Password Change Company",
        "password-change@example.com",
        "InitialPassword123!",
    )
    user = registration.json()["user"]
    headers = {"Authorization": f"Bearer {registration.json()['access_token']}"}

    rejected = client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"current_password": "WrongPassword123!", "new_password": "ChangedPassword123!"},
    )
    assert rejected.status_code == 403

    changed = client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"current_password": "InitialPassword123!", "new_password": "ChangedPassword123!"},
    )
    assert changed.status_code == 204

    old_login = client.post(
        "/api/v1/auth/login",
        json={"tenant_id": user["tenant_id"], "email": user["email"], "password": "InitialPassword123!"},
    )
    new_login = client.post(
        "/api/v1/auth/login",
        json={"tenant_id": user["tenant_id"], "email": user["email"], "password": "ChangedPassword123!"},
    )
    assert old_login.status_code == 401
    assert new_login.status_code == 200


def test_same_email_can_belong_to_different_tenants(client):
    first = register_company(
        client,
        "Company One",
        "shared@example.com",
        "StrongPassword123!",
    )

    second = register_company(
        client,
        "Company Two",
        "shared@example.com",
        "AnotherStrongPassword123!",
    )

    assert first.status_code == 201
    assert second.status_code == 201

    first_user = first.json()["user"]
    second_user = second.json()["user"]

    assert first_user["tenant_id"] != second_user["tenant_id"]
    assert first_user["id"] != second_user["id"]

    first_profile = client.get(
        "/api/v1/auth/me",
        headers={
            "Authorization": f"Bearer {first.json()['access_token']}"
        },
        params={"tenant_id": second_user["tenant_id"]},
    )

    assert first_profile.status_code == 200
    assert first_profile.json()["tenant_id"] == first_user["tenant_id"]


def test_profile_rejects_missing_or_invalid_token(client):
    missing = client.get("/api/v1/auth/me")

    assert missing.status_code == 401

    invalid = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": "Bearer invalid-token"},
    )

    assert invalid.status_code == 401


def test_registration_rejects_short_password(client):
    response = register_company(
        client,
        "Company Gamma",
        "admin@example.com",
        "short",
    )

    assert response.status_code == 422


def test_registration_can_be_disabled(client, monkeypatch):
    class DisabledRegistrationSettings:
        allow_tenant_registration = False

    monkeypatch.setattr(
        identity_router,
        "get_settings",
        lambda: DisabledRegistrationSettings(),
    )

    response = register_company(
        client,
        "Disabled Registration",
        "disabled@example.com",
        "StrongPassword123!",
    )

    assert response.status_code == 403


def test_configuration_rejects_placeholder_jwt_secret():
    with pytest.raises(ValueError):
        Settings(
            DATABASE_URL="sqlite+pysqlite://",
            JWT_SECRET_KEY="replace_with_a_secure_random_secret",
        )


def test_generated_secret_is_accepted_in_production():
    secret = generate_jwt_secret()
    settings = Settings(
        _env_file=None,
        DATABASE_URL="sqlite+pysqlite://",
        JWT_SECRET_KEY=secret,
        environment="production",
    )

    assert len(settings.jwt_secret_key) == 64
    assert all(character in "0123456789abcdef" for character in secret)


def test_database_fields_build_a_quoted_tls_url_without_repr_leaking_password(
    monkeypatch, tmp_path
):
    for key in (
        "DATABASE_URL", "DATABASE_HOST", "DATABASE_PORT", "DATABASE_NAME",
        "DATABASE_USERNAME", "DATABASE_PASSWORD", "DATABASE_SSLMODE",
        "DATABASE_SSLROOTCERT",
    ):
        monkeypatch.delenv(key, raising=False)
    password = "unit:test@secret/path"
    ca_bundle = tmp_path / "rds-global-bundle.pem"
    ca_bundle.write_text("synthetic CA bundle placeholder", encoding="ascii")
    settings = Settings(
        _env_file=None,
        DATABASE_HOST="db.example.internal",
        DATABASE_PORT=5432,
        DATABASE_NAME="enterprise_ai",
        DATABASE_USERNAME="platform_app",
        DATABASE_PASSWORD=password,
        DATABASE_SSLMODE="verify-full",
        DATABASE_SSLROOTCERT=str(ca_bundle),
        JWT_SECRET_KEY=generate_jwt_secret(),
        environment="production",
    )
    assert settings.database_url.startswith("postgresql+psycopg://platform_app:")
    assert "unit%3Atest%40secret%2Fpath" in settings.database_url
    parsed_database_url = make_url(settings.database_url)
    assert parsed_database_url.query["sslmode"] == "verify-full"
    assert parsed_database_url.query["sslrootcert"] == str(ca_bundle)
    assert password not in repr(settings)


def test_verify_full_database_url_overrides_weaker_url_mode_and_requires_ca(
    tmp_path,
):
    ca_bundle = tmp_path / "rds-global-bundle.pem"
    ca_bundle.write_text("synthetic CA bundle placeholder", encoding="ascii")
    settings = Settings(
        _env_file=None,
        DATABASE_URL=(
            "postgresql+psycopg://platform_app:synthetic@db.example.internal/"
            "enterprise_ai?sslmode=require"
        ),
        DATABASE_SSLMODE="verify-full",
        DATABASE_SSLROOTCERT=str(ca_bundle),
        JWT_SECRET_KEY=generate_jwt_secret(),
        environment="production",
    )

    parsed_database_url = make_url(settings.database_url)
    assert parsed_database_url.query["sslmode"] == "verify-full"
    assert parsed_database_url.query["sslrootcert"] == str(ca_bundle)


def test_strict_database_tls_fails_clearly_when_ca_bundle_is_missing():
    with pytest.raises(ValueError, match="DATABASE_SSLROOTCERT.*readable CA bundle"):
        Settings(
            _env_file=None,
            DATABASE_HOST="db.example.internal",
            DATABASE_NAME="enterprise_ai",
            DATABASE_USERNAME="platform_app",
            DATABASE_PASSWORD="synthetic-test-password",
            DATABASE_SSLMODE="verify-full",
            JWT_SECRET_KEY=generate_jwt_secret(),
            environment="production",
        )


def test_production_postgres_refuses_non_verifying_sslmode():
    with pytest.raises(ValueError, match="verify-full is required for production"):
        Settings(
            _env_file=None,
            DATABASE_URL=(
                "postgresql+psycopg://platform_app:synthetic@db.example.internal/"
                "enterprise_ai?sslmode=require"
            ),
            JWT_SECRET_KEY=generate_jwt_secret(),
            environment="production",
        )


def test_local_sqlite_configuration_does_not_require_an_rds_ca_bundle():
    settings = Settings(
        _env_file=None,
        DATABASE_URL="sqlite+pysqlite://",
        DATABASE_SSLMODE="verify-full",
        JWT_SECRET_KEY=generate_jwt_secret(),
        environment="development",
    )

    assert settings.database_url == "sqlite+pysqlite://"


def test_database_fields_are_required_when_database_url_is_absent(monkeypatch):
    for key in (
        "DATABASE_URL", "DATABASE_HOST", "DATABASE_PORT", "DATABASE_NAME",
        "DATABASE_USERNAME", "DATABASE_PASSWORD",
    ):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValueError, match="DATABASE_HOST"):
        Settings(
            _env_file=None,
            JWT_SECRET_KEY=generate_jwt_secret(),
            environment="production",
        )


def test_short_platform_bootstrap_token_disables_only_local_bootstrap():
    settings = Settings(
        _env_file=None,
        DATABASE_URL="sqlite+pysqlite://",
        JWT_SECRET_KEY=generate_jwt_secret(),
        PLATFORM_BOOTSTRAP_TOKEN="too-short",
        environment="development",
    )
    assert settings.platform_bootstrap_token is None


def test_short_platform_bootstrap_token_is_rejected_outside_development():
    with pytest.raises(ValueError, match="PLATFORM_BOOTSTRAP_TOKEN"):
        Settings(
            _env_file=None,
            DATABASE_URL="sqlite+pysqlite://",
            JWT_SECRET_KEY=generate_jwt_secret(),
            PLATFORM_BOOTSTRAP_TOKEN="too-short",
            environment="production",
        )


@pytest.mark.parametrize(
    "secret",
    [
        "0" * 64,
        "0123456789abcdef" * 4,
        "000102030405060708090a0b0c0d0e0f"
        "101112131415161718191a1b1c1d1e1f",
    ],
)
def test_configuration_rejects_predictable_jwt_secrets(secret):
    with pytest.raises(ValueError):
        Settings(
            _env_file=None,
            DATABASE_URL="sqlite+pysqlite://",
            JWT_SECRET_KEY=secret,
            environment="production",
        )


def test_configuration_requires_explicit_jwt_secret(monkeypatch):
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)

    with pytest.raises(ValueError):
        Settings(
            _env_file=None,
            DATABASE_URL="sqlite+pysqlite://",
        )
