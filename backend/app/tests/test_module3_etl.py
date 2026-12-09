import io
import os
from types import SimpleNamespace
from urllib.parse import urlparse, unquote
from uuid import UUID

import psycopg
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.app.identity.router as identity_router
from backend.app.core.config import get_settings
from backend.app.db.base import Base
from backend.app.db.session import get_db
from backend.app.main import app
from backend.app.data_ingestion.csv_etl import (
    extract_csv,
    normalize_amount,
    normalize_currency,
    normalize_date,
    normalize_email,
    transform_and_validate,
)
from backend.app.integrations.postgres_connector import (
    ConnectorConfigurationError,
    test_postgres_connection as connector_test,
)


@pytest.fixture
def etl_db(monkeypatch):
    from types import SimpleNamespace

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


def headers(result):
    return {"Authorization": f"Bearer {result.json()['access_token']}"}


def test_csv_extraction_valid_and_rejects_duplicate_headers():
    headers_found, rows = extract_csv(
        b"title,description,amount\nLaptop,Office laptop,800\n",
        100,
    )
    assert headers_found == ["title", "description", "amount"]
    assert len(rows) == 1

    with pytest.raises(ValueError, match="duplicate headers"):
        extract_csv(
            b"title,title,description\nA,B,C\n",
            100,
        )


def test_csv_extraction_rejects_empty_encoding_and_limits():
    with pytest.raises(ValueError, match="empty"):
        extract_csv(b"", 100)
    with pytest.raises(ValueError, match="UTF-8"):
        extract_csv(b"\xff\xfe", 100)
    with pytest.raises(ValueError, match="maximum row count"):
        extract_csv(
            b"title,description\nA,B\nC,D\n",
            1,
        )


def test_transformations_validation_and_duplicate_detection():
    assert normalize_date("2026-12-10") == "2026-12-10"
    assert normalize_amount("$1,200.50") == "1200.50"
    assert normalize_currency(" usd ") == "USD"
    assert normalize_email("USER@Example.COM") == "user@example.com"

    headers, rows = extract_csv(
        b"title,description,amount,currency,email\n"
        b"Laptop,Office laptop,800,usd,user@example.com\n"
        b",Missing title,nope,US,invalid\n"
        b"Laptop,Office laptop,800,usd,user@example.com\n",
        100,
    )
    mapping = {
        "title": "title",
        "description": "description",
        "amount": "amount",
        "currency": "currency",
        "email": "email",
    }
    valid, errors = transform_and_validate(
        headers,
        rows,
        mapping,
        "purchase_request",
    )
    assert len(valid) == 1
    codes = {error["error_code"] for error in errors}
    assert "REQUIRED_FIELD" in codes
    assert "INVALID_VALUE" in codes
    assert "DUPLICATE_RECORD" in codes


def test_csv_preview_import_and_cross_tenant_isolation(etl_db):
    client, SessionLocal = etl_db
    tenant_a = register(client, "Tenant A", "a@etl.example")
    tenant_b = register(client, "Tenant B", "b@etl.example")
    assert tenant_a.status_code == 201
    assert tenant_b.status_code == 201

    csv_content = (
        b"title,description,amount,currency\n"
        b"Laptop,Office laptop,800,USD\n"
        b"Monitor,Replacement monitor,200,USD\n"
    )
    mapping = (
        '{"title":"title","description":"description",'
        '"amount":"amount","currency":"currency"}'
    )
    tenant_a_headers = headers(tenant_a)
    preview = client.post(
        "/api/v1/imports/preview",
        headers=tenant_a_headers,
        files={"file": ("requests.csv", io.BytesIO(csv_content), "text/csv")},
        data={"request_type": "purchase_request", "mapping": mapping},
    )
    assert preview.status_code == 200
    assert preview.json()["total_rows"] == 2
    assert preview.json()["valid_rows"] == 2

    created = client.post(
        "/api/v1/imports",
        headers=tenant_a_headers,
        files={"file": ("requests.csv", io.BytesIO(csv_content), "text/csv")},
        data={"request_type": "purchase_request", "mapping": mapping},
    )
    assert created.status_code == 201
    report = created.json()
    assert report["inserted_rows"] == 2
    assert report["rejected_rows"] == 0

    import_id = report["id"]
    retry = client.post(
        f"/api/v1/imports/{import_id}/retry",
        headers=tenant_a_headers,
    )
    assert retry.status_code == 200

    tenant_b_headers = headers(tenant_b)
    assert client.get(
        f"/api/v1/imports/{import_id}",
        headers=tenant_b_headers,
    ).status_code == 404
    assert client.get(
        f"/api/v1/imports/{import_id}/errors",
        headers=tenant_b_headers,
    ).status_code == 404


def test_integration_cross_tenant_and_secret_redaction(etl_db):
    client, _ = etl_db
    tenant_a = register(client, "Integration A", "integ-a@etl.example")
    tenant_b = register(client, "Integration B", "integ-b@etl.example")
    auth = headers(tenant_a)
    created = client.post(
        "/api/v1/integrations",
        headers=auth,
        json={
            "name": "Warehouse",
            "provider": "postgresql",
            "secret_reference": "ETL_SOURCE_SECRET_WAREHOUSE_DB_PASSWORD",
            "config": {
                "host": "db",
                "port": 5432,
                "database": "warehouse",
                "username": "readonly",
                "table": "public.purchase_requests",
            },
        },
    )
    assert created.status_code == 201
    result = created.json()
    assert "password" not in result
    assert "credentials" not in result
    integration_id = result["id"]
    assert client.get(
        f"/api/v1/integrations/{integration_id}",
        headers=headers(tenant_b),
    ).status_code == 404


def test_postgres_connector_rejects_unapproved_host_and_unsafe_table():
    with pytest.raises(ConnectorConfigurationError):
        connector_test(
            {
                "host": "evil.example",
                "database": "warehouse",
                "username": "readonly",
                "secret_reference": "WAREHOUSE_DB_PASSWORD",
                "table": "requests",
            },
            {"db", "localhost"},
        )


def test_lifecycle_transitions_and_invalid_transition():
    from backend.app.data_ingestion.lifecycle import (
        InvalidImportTransition,
        transition_import,
    )

    job = type("Job", (), {"status": "pending"})()
    transition_import(job, "extracting")
    transition_import(job, "validating")
    transition_import(job, "transforming")
    transition_import(job, "loading")
    transition_import(job, "completed")
    with pytest.raises(InvalidImportTransition):
        transition_import(job, "extracting")

    job.status = "loading"
    transition_import(job, "completed_with_errors")

    job.status = "extracting"
    with pytest.raises(InvalidImportTransition):
        transition_import(job, "completed")


def test_canonical_request_type_aliases():
    from backend.app.data_ingestion.csv_etl import canonical_request_type

    assert canonical_request_type("purchase") == "purchase_request"
    assert canonical_request_type("purchase_request") == "purchase_request"
    assert canonical_request_type("customer complaint") == "customer_complaint"
    with pytest.raises(ValueError):
        canonical_request_type("unknown_category")


def test_real_postgres_extraction_and_loading(monkeypatch):
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL is required for PostgreSQL integration test")

    database_url = os.environ["DATABASE_URL"].replace(
        "postgresql+psycopg://",
        "postgresql://",
    )
    parsed = urlparse(database_url)
    password = unquote(parsed.password or "")

    tenant_id = uuid4()
    user_id = uuid4()

    secret_name = "ETL_SOURCE_SECRET_PG_TEST_PASSWORD"
    monkeypatch.setenv(secret_name, password)
    source_table = "module3_etl_source"

    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                f'DROP TABLE IF EXISTS "{source_table}"'
            )
            cursor.execute(
                f'CREATE TABLE "{source_table}" '
                "(title text, description text, amount text, currency text)"
            )
            cursor.execute(
                f'INSERT INTO "{source_table}" '
                "(title, description, amount, currency) "
                "VALUES (%s, %s, %s, %s)",
                ("PG Laptop", "PostgreSQL sourced request", "450", "USD"),
            )

    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO tenants (id, name, status, created_at) VALUES (%s,%s,%s,now())",
                (tenant_id, f"Postgres Tenant {tenant_id}", "active"),
            )
            cursor.execute(
                "INSERT INTO users (id, tenant_id, email, password_hash, status, created_at) "
                "VALUES (%s,%s,%s,%s,%s,now())",
                (user_id, tenant_id, f"{tenant_id}@example.com", "test-only", "active"),
            )

    engine = create_engine(database_url)
    RealSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = RealSession()
    from backend.app.models import Integration, BusinessRequest
    from backend.app.data_ingestion.service import run_database_import

    integration = Integration(
        tenant_id=tenant_id,
        name="Real PostgreSQL Source",
        provider="postgresql",
        status="connected",
        secret_reference=secret_name,
        config={
            "host": "db",
            "port": 5432,
            "database": parsed.path.lstrip("/"),
            "username": parsed.username,
            "table": source_table,
            "secret_reference": secret_name,
        },
    )
    db.add(integration)
    db.flush()
    job = run_database_import(
        db,
        tenant_id,
        user_id,
        integration,
        {
            "title": "title",
            "description": "description",
            "amount": "amount",
            "currency": "currency",
        },
        "purchase_request",
        100,
        {"db", "localhost"},
        "ETL_SOURCE_SECRET_",
        allow_private_hosts={"db", "localhost"},
    )
    assert job.status == "completed", job.error_summary
    assert job.inserted_rows == 1
    loaded = db.scalars(
        select(BusinessRequest).where(
            BusinessRequest.tenant_id == tenant_id,
        )
    ).all()
    assert len(loaded) == 1
    assert loaded[0].payload["title"] == "PG Laptop"

    repeated = run_database_import(
        db,
        tenant_id,
        user_id,
        integration,
        {
            "title": "title",
            "description": "description",
            "amount": "amount",
            "currency": "currency",
        },
        "purchase_request",
        100,
        {"db", "localhost"},
        "ETL_SOURCE_SECRET_",
        allow_private_hosts={"db", "localhost"},
    )
    assert repeated.status == "completed"
    assert repeated.inserted_rows == 0
    assert repeated.skipped_rows == 1
    repeated_loaded = db.scalars(
        select(BusinessRequest).where(
            BusinessRequest.tenant_id == tenant_id,
        )
    ).all()
    assert len(repeated_loaded) == 1
    db.close()
    engine.dispose()

    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(f'DROP TABLE IF EXISTS "{source_table}"')
            cursor.execute("DELETE FROM tenants WHERE id = %s", (tenant_id,))


def test_real_postgres_tenant_isolation_and_cross_tenant_access(monkeypatch):
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL is required for PostgreSQL tenant-isolation test")

    db_url = os.environ["DATABASE_URL"].replace(
        "postgresql+psycopg://",
        "postgresql://",
    )
    engine = create_engine(db_url)
    RealSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        db = RealSession()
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
    client = TestClient(app)
    tenant_a = register(client, f"PG Tenant A {uuid4().hex}", f"a-{uuid4().hex}@example.com")
    tenant_b = register(client, f"PG Tenant B {uuid4().hex}", f"b-{uuid4().hex}@example.com")
    assert tenant_a.status_code == 201
    assert tenant_b.status_code == 201

    tenant_a_id = UUID(tenant_a.json()["user"]["tenant_id"])
    tenant_b_id = UUID(tenant_b.json()["user"]["tenant_id"])
    headers_a = headers(tenant_a)
    headers_b = headers(tenant_b)

    created = client.post(
        "/api/v1/integrations",
        headers=headers_b,
        json={
            "name": f"Tenant B Source {uuid4().hex}",
            "provider": "postgresql",
            "secret_reference": f"ETL_SOURCE_SECRET_{uuid4().hex.upper()}",
            "config": {"host": "db", "database": "enterprise_ai", "username": "readonly", "table": "public.purchase_requests"},
        },
    )
    assert created.status_code == 201
    integration_id = created.json()["id"]

    db_url = os.environ["DATABASE_URL"].replace(
        "postgresql+psycopg://",
        "postgresql://",
    )

    with psycopg.connect(db_url) as connection:
        with connection.cursor() as cursor:
            job_id = uuid4()
            cursor.execute(
                """
                INSERT INTO import_jobs (
                    id, tenant_id, created_by, source_type, source_name, status,
                    mapping, request_type, source_metadata, total_rows, valid_rows,
                    inserted_rows, skipped_rows, rejected_rows, error_summary,
                    started_at, created_at, updated_at
                )
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now(),now(),now())
                """,
                (
                    job_id,
                    tenant_b_id,
                    UUID(tenant_b.json()["user"]["id"]),
                    "csv",
                    "tenant-b.csv",
                    "pending",
                    "{}",
                    "purchase_request",
                    "{}",
                    0,
                    0,
                    0,
                    0,
                    0,
                    "{}",
                ),
            )

    assert client.get("/api/v1/imports", headers=headers_a).json() == []
    assert client.get(f"/api/v1/imports/{job_id}", headers=headers_a).status_code == 404
    assert client.get(f"/api/v1/imports/{job_id}/errors", headers=headers_a).status_code == 404
    assert client.post(f"/api/v1/imports/{job_id}/retry", headers=headers_a).status_code in {404, 422}
    assert client.post(f"/api/v1/imports/{job_id}/cancel", headers=headers_a).status_code == 404
    assert client.get(f"/api/v1/integrations/{integration_id}", headers=headers_a).status_code == 404
    assert client.post(f"/api/v1/integrations/{integration_id}/test", headers=headers_a).status_code in {404, 403}

    with psycopg.connect(db_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM import_jobs WHERE id = %s", (job_id,))
            cursor.execute("DELETE FROM integrations WHERE id = %s", (UUID(integration_id),))
            cursor.execute("DELETE FROM tenants WHERE id = %s", (tenant_a_id,))
            cursor.execute("DELETE FROM tenants WHERE id = %s", (tenant_b_id,))
            cursor.execute(
                "SELECT count(*) FROM tenants WHERE id IN (%s,%s)",
                (tenant_a_id, tenant_b_id),
            )
            assert cursor.fetchone()[0] == 0
    app.dependency_overrides.clear()
    engine.dispose()


def test_real_postgres_tenant_scoped_import_uniqueness_and_rollback():
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL is required for PostgreSQL uniqueness test")

    db_url = os.environ["DATABASE_URL"].replace(
        "postgresql+psycopg://",
        "postgresql://",
    )
    tenant_id = uuid4()
    user_id = uuid4()
    fingerprint = "a" * 64

    with psycopg.connect(db_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO tenants (id, name, status, created_at) VALUES (%s,%s,%s,now())",
                (tenant_id, f"Concurrency {tenant_id}", "active"),
            )
            cursor.execute(
                "INSERT INTO users (id, tenant_id, email, password_hash, status, created_at) "
                "VALUES (%s,%s,%s,%s,%s,now())",
                (user_id, tenant_id, f"{tenant_id}@example.test", "test-only", "active"),
            )

    try:
        first = psycopg.connect(db_url)
        second = psycopg.connect(db_url)
        first.autocommit = False
        second.autocommit = False
        outcomes = []
        for connection in (first, second):
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        INSERT INTO business_requests (
                            id, tenant_id, submitted_by, request_type, status,
                            payload, import_fingerprint, created_at, updated_at
                        ) VALUES (%s,%s,%s,%s,%s,%s,%s,now(),now())
                        """,
                        (
                            uuid4(),
                            tenant_id,
                            user_id,
                            "purchase_request",
                            "submitted",
                            '{"title":"Concurrent"}',
                            fingerprint,
                        ),
                    )
                connection.commit()
                outcomes.append("inserted")
            except psycopg.errors.UniqueViolation:
                connection.rollback()
                outcomes.append("skipped")
        first.close()
        second.close()
        assert sorted(outcomes) == ["inserted", "skipped"]
    finally:
        with psycopg.connect(db_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM tenants WHERE id = %s", (tenant_id,))


def test_real_postgres_partial_load_invalid_duplicate_and_retry():
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL is required for PostgreSQL partial-load test")

    db_url = os.environ["DATABASE_URL"].replace(
        "postgresql+psycopg://",
        "postgresql://",
    )
    tenant_id = uuid4()
    user_id = uuid4()

    with psycopg.connect(db_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO tenants (id, name, status, created_at) VALUES (%s,%s,%s,now())",
                (tenant_id, f"Partial Load {tenant_id}", "active"),
            )
            cursor.execute(
                "INSERT INTO users (id, tenant_id, email, password_hash, status, created_at) "
                "VALUES (%s,%s,%s,%s,%s,now())",
                (user_id, tenant_id, f"{tenant_id}@example.com", "test-only", "active"),
            )

    engine = create_engine(db_url)
    SessionForLoad = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = SessionForLoad()
    from backend.app.data_ingestion.service import run_csv_import
    from backend.app.models import BusinessRequest

    content = (
        b"title,description,amount,currency\n"
        b"Valid Request,Valid description,100,USD\n"
        b",Missing title,200,USD\n"
    )
    job = run_csv_import(
        db,
        tenant_id,
        user_id,
        "partial.csv",
        content,
        {"title": "title", "description": "description", "amount": "amount", "currency": "currency"},
        "purchase_request",
        100,
    )
    assert job.status == "completed_with_errors"
    assert job.inserted_rows == 1
    assert job.rejected_rows == 1

    retry = run_csv_import(
        db,
        tenant_id,
        user_id,
        "partial-retry.csv",
        content,
        {"title": "title", "description": "description", "amount": "amount", "currency": "currency"},
        "purchase_request",
        100,
    )
    assert retry.status == "completed_with_errors"
    assert retry.inserted_rows == 0
    assert retry.skipped_rows == 1

    loaded = db.scalars(
        select(BusinessRequest).where(
            BusinessRequest.tenant_id == tenant_id,
        )
    ).all()
    assert len(loaded) == 1
    db.close()
    engine.dispose()

    with psycopg.connect(db_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM tenants WHERE id = %s", (tenant_id,))


def test_postgres_connection_timeout_and_loopback_restriction():
    started = time.monotonic()
    with pytest.raises(ConnectorConfigurationError):
        connector_test(
            {
                "host": "127.0.0.1",
                "port": 1,
                "database": "warehouse",
                "username": "readonly",
                "secret_reference": "ETL_SOURCE_SECRET_TEST",
                "table": "requests",
            },
            {"127.0.0.1"},
            timeout_seconds=1,
            allow_private_hosts={"127.0.0.1"},
        )
    assert time.monotonic() - started < 3.5


def test_real_postgres_loading_failure_rolls_back():
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL is required for PostgreSQL rollback test")

    tenant_id = uuid4()
    user_id = uuid4()
    suffix = uuid4().hex
    trigger_name = f"module3_fail_{suffix}"
    function_name = f"module3_fail_fn_{suffix}"
    db_url = os.environ["DATABASE_URL"].replace(
        "postgresql+psycopg://",
        "postgresql://",
    )

    with psycopg.connect(db_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO tenants (id, name, status, created_at) VALUES (%s,%s,%s,now())",
                (tenant_id, f"Rollback {tenant_id}", "active"),
            )
            cursor.execute(
                "INSERT INTO users (id, tenant_id, email, password_hash, status, created_at) "
                "VALUES (%s,%s,%s,%s,%s,now())",
                (user_id, tenant_id, f"{tenant_id}@example.com", "test-only", "active"),
            )

    with psycopg.connect(db_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                CREATE OR REPLACE FUNCTION {function_name}()
                RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    IF NEW.payload->>'title' = 'ROLLBACK_ME' THEN
                        RAISE EXCEPTION 'intentional module3 rollback test';
                    END IF;
                    RETURN NEW;
                END;
                $$;
                """
            )
            cursor.execute(
                f"""
                CREATE TRIGGER {trigger_name}
                BEFORE INSERT ON business_requests
                FOR EACH ROW EXECUTE FUNCTION {function_name}()
                """
            )

    try:
        engine = create_engine(db_url)
        SessionForRollback = sessionmaker(
            bind=engine,
            autoflush=False,
            autocommit=False,
        )
        db = SessionForRollback()
        from backend.app.data_ingestion.service import run_csv_import
        from backend.app.models import BusinessRequest
        job = run_csv_import(
            db,
            tenant_id,
            user_id,
            "rollback.csv",
            b"title,description\nROLLBACK_ME,Rollback description\n",
            {"title": "title", "description": "description"},
            "purchase_request",
            100,
        )
        assert job.status == "failed"
        assert db.scalar(
            select(BusinessRequest).where(
                BusinessRequest.tenant_id == tenant_id,
            )
        ) is None
        db.close()
        engine.dispose()
    finally:
        with psycopg.connect(db_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"DROP TRIGGER IF EXISTS {trigger_name} ON business_requests"
                )
                cursor.execute(f"DROP FUNCTION IF EXISTS {function_name}()")
                cursor.execute("DELETE FROM tenants WHERE id = %s", (tenant_id,))
