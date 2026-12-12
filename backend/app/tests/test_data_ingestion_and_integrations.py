import concurrent.futures
import importlib.util
import json
import io
import os
from pathlib import Path
import secrets
import socket
import socketserver
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace
from urllib.parse import unquote, urlparse
from uuid import UUID, uuid4

import psycopg
from psycopg import sql

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.app.identity.router as identity_router
import backend.app.api.routes.imports as imports_routes
import backend.app.api.routes.integrations as integrations_routes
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
    authorized_secret_environment_variable,
    resolve_password_with_prefix,
    test_postgres_connection as connector_test,
    validate_resolved_host_addresses,
    _connection_options,
)


@pytest.fixture
def etl_db(monkeypatch):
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
    monkeypatch.setitem(app.dependency_overrides, get_db, override_get_db)
    try:
        with TestClient(app) as client:
            yield client, SessionLocal
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture
def postgres_url():
    value = os.environ.get("M3_TEST_DATABASE_URL")
    if not value:
        pytest.skip(
            "M3_TEST_DATABASE_URL must point to an isolated PostgreSQL test database"
        )
    parsed = urlparse(value)
    database = parsed.path.lstrip("/")
    if (
        database != "m3_test"
        or not (parsed.hostname or "").startswith("m3-postgres-test-")
    ):
        pytest.fail(
            "Refusing PostgreSQL integration test target; it must be a dedicated "
            "m3_test database on the isolated m3-postgres-test network alias"
        )
    return value.replace("postgresql+psycopg://", "postgresql://", 1)


@pytest.fixture
def postgres_api(postgres_url, monkeypatch):
    engine = create_engine(postgres_url)
    session_factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
    )

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(
        identity_router,
        "get_settings",
        lambda: SimpleNamespace(allow_tenant_registration=True),
    )
    monkeypatch.setitem(app.dependency_overrides, get_db, override_get_db)
    try:
        with TestClient(app) as client:
            yield client
    finally:
        engine.dispose()


@contextmanager
def cleanup_postgres_tenants(database_url):
    tenant_ids = []
    try:
        yield tenant_ids.append
    finally:
        if tenant_ids:
            with psycopg.connect(database_url) as connection:
                with connection.cursor() as cursor:
                    for tenant_id in tenant_ids:
                        cursor.execute(
                            "DELETE FROM tenants WHERE id = %s",
                            (tenant_id,),
                        )


@contextmanager
def postgres_tenant(database_url, label="Module 3 test"):
    tenant_id = uuid4()
    user_id = uuid4()
    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO tenants (id, name, status, created_at) "
                "VALUES (%s,%s,%s,now())",
                (tenant_id, f"{label} {tenant_id}", "active"),
            )
            cursor.execute(
                "INSERT INTO users "
                "(id, tenant_id, email, password_hash, status, created_at) "
                "VALUES (%s,%s,%s,%s,%s,now())",
                (
                    user_id,
                    tenant_id,
                    f"{tenant_id}@example.test",
                    "test-only",
                    "active",
                ),
            )
    try:
        yield tenant_id, user_id
    finally:
        with psycopg.connect(database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM tenants WHERE id = %s", (tenant_id,))


def load_identity_recovery_migration():
    path = (
        Path(__file__).resolve().parents[2]
        / "migrations"
        / "versions"
        / "d3e2f1a4c6b8_module_2_schema_recovery_and_identity_backfill.py"
    )
    spec = importlib.util.spec_from_file_location(
        "module3_identity_recovery_migration",
        path,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load the identity recovery migration")
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def insert_legacy_business_request(
    cursor,
    tenant_id,
    user_id,
    request_type,
    payload,
    request_id=None,
):
    request_id = request_id or uuid4()
    fingerprint = uuid4().hex + uuid4().hex
    cursor.execute(
        """
        INSERT INTO business_requests (
            id, tenant_id, submitted_by, request_type, status, payload,
            import_fingerprint, import_identity_key, created_at, updated_at
        )
        VALUES (%s,%s,%s,%s,'submitted',%s::jsonb,%s,NULL,now(),now())
        """,
        (
            request_id,
            tenant_id,
            user_id,
            request_type,
            json.dumps(payload),
            fingerprint,
        ),
    )
    return request_id, fingerprint


@contextmanager
def temporary_source_table(database_url):
    table_name = f"m3_source_{uuid4().hex}"
    identifier = sql.Identifier("public", table_name)
    created = False
    try:
        with psycopg.connect(database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    sql.SQL(
                        "CREATE TABLE {} "
                        "(title text, description text, amount text, currency text, "
                        "external_request_id text)"
                    ).format(identifier)
                )
                cursor.execute(
                    sql.SQL(
                        "INSERT INTO {} "
                        "(title, description, amount, currency, external_request_id) "
                        "VALUES (%s, %s, %s, %s, %s)"
                    ).format(identifier),
                    (
                        "PG Laptop",
                        "PostgreSQL sourced request",
                        "450",
                        "USD",
                        "request-001",
                    ),
                )
        created = True
        yield table_name
    finally:
        if created:
            with psycopg.connect(database_url) as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        sql.SQL("DROP TABLE IF EXISTS {}").format(identifier)
                    )


@contextmanager
def postgres_readonly_role(database_url, table_name):
    role_name = f"m3_ro_{uuid4().hex}"
    password = secrets.token_urlsafe(24)
    parsed = urlparse(database_url)
    role_identifier = sql.Identifier(role_name)
    table_identifier = sql.Identifier("public", table_name)
    created = False
    try:
        with psycopg.connect(database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        role_identifier,
                        sql.Literal(password),
                    )
                )
                cursor.execute(
                    sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                        sql.Identifier(parsed.path.lstrip("/")),
                        role_identifier,
                    )
                )
                cursor.execute(
                    sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(
                        role_identifier
                    )
                )
                cursor.execute(
                    sql.SQL("GRANT SELECT ON TABLE {} TO {}").format(
                        table_identifier,
                        role_identifier,
                    )
                )
        created = True
        yield role_name, password
    finally:
        if created:
            with psycopg.connect(database_url) as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {} FROM {}").format(
                            table_identifier,
                            role_identifier,
                        )
                    )
                    cursor.execute(
                        sql.SQL("REVOKE USAGE ON SCHEMA public FROM {}").format(
                            role_identifier
                        )
                    )
                    cursor.execute(
                        sql.SQL("REVOKE CONNECT ON DATABASE {} FROM {}").format(
                            sql.Identifier(parsed.path.lstrip("/")),
                            role_identifier,
                        )
                    )
                    cursor.execute(
                        sql.SQL("DROP ROLE {}").format(role_identifier)
                    )


def configure_test_secret(monkeypatch, routes, tenant_id, alias, env_name):
    settings = SimpleNamespace(
        source_secret_prefix="ETL_SOURCE_SECRET_",
        source_secret_bindings=json.dumps({
            str(tenant_id): {alias: env_name},
        }),
        source_sslmode="disable",
        source_sslrootcert=None,
        approved_database_hosts="db",
        allow_private_database_hosts="db",
    )
    monkeypatch.setattr(routes, "get_settings", lambda: settings)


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
    assert len(valid) == 2
    assert valid[0]["identity_key"] is None
    assert valid[1]["identity_key"] is None
    codes = {error["error_code"] for error in errors}
    assert "REQUIRED_FIELD" in codes
    assert "INVALID_VALUE" in codes
    assert "DUPLICATE_RECORD" not in codes


def test_configured_identity_mapping_reports_missing_key():
    headers_found, rows = extract_csv(
        b"external_id,title,description\n,Invoice,Invoice description\n",
        10,
    )
    valid, errors = transform_and_validate(
        headers_found,
        rows,
        {
            "external_id": "external_transaction_id",
            "title": "title",
            "description": "description",
        },
        "financial_transaction",
    )
    assert valid == []
    assert [(error["error_code"], error["field_name"]) for error in errors] == [
        ("MISSING_IDENTITY_KEY", "external_transaction_id"),
    ]


def test_composite_identity_mapping_must_include_each_configured_component():
    headers_found, rows = extract_csv(
        b"vendor,title,description\nacme,Invoice,Invoice description\n",
        10,
    )
    with pytest.raises(ValueError, match="must map all required fields"):
        transform_and_validate(
            headers_found,
            rows,
            {
                "vendor": "vendor_id",
                "title": "title",
                "description": "description",
            },
            "vendor_invoice",
        )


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


def test_integration_cross_tenant_and_secret_redaction(etl_db, monkeypatch):
    client, _ = etl_db
    tenant_a = register(client, "Integration A", "integ-a@etl.example")
    tenant_b = register(client, "Integration B", "integ-b@etl.example")
    env_name = "ETL_SOURCE_SECRET_TEST_WAREHOUSE"
    monkeypatch.setenv(env_name, "test-only-source-password")
    configure_test_secret(
        monkeypatch,
        integrations_routes,
        UUID(tenant_a.json()["user"]["tenant_id"]),
        "warehouse",
        env_name,
    )
    auth = headers(tenant_a)
    created = client.post(
        "/api/v1/integrations",
        headers=auth,
        json={
            "name": "Warehouse",
            "provider": "postgresql",
            "secret_reference": "warehouse",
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
                "secret_reference": "warehouse",
                "table": "requests",
            },
            {"db", "localhost"},
        )


def test_secret_prefix_and_tenant_allowlist_fail_closed(monkeypatch):
        for prefix in ("", "NOPE", "bad-prefix_"):
            with pytest.raises(ConnectorConfigurationError):
                authorized_secret_environment_variable(
                    "tenant-a",
                    "warehouse",
                    {"tenant-a": {"warehouse": "ETL_SOURCE_SECRET_WAREHOUSE"}},
                    prefix,
                )

        with pytest.raises(ConnectorConfigurationError, match="not authorized"):
            authorized_secret_environment_variable(
                "tenant-b",
                "warehouse",
                {"tenant-a": {"warehouse": "ETL_SOURCE_SECRET_WAREHOUSE"}},
                "ETL_SOURCE_SECRET_",
            )
        with pytest.raises(ConnectorConfigurationError, match="not authorized"):
            authorized_secret_environment_variable(
                "tenant-a",
                "warehouse",
                {"tenant-a": {"warehouse": "DATABASE_URL"}},
                "ETL_SOURCE_SECRET_",
            )

        with pytest.raises(ConnectorConfigurationError, match="unavailable"):
            resolve_password_with_prefix(
                "ETL_SOURCE_SECRET_DOES_NOT_EXIST",
                "ETL_SOURCE_SECRET_",
            )


def test_connector_pins_validated_ip_and_keeps_tls_hostname(monkeypatch):
    secret_name = "ETL_SOURCE_SECRET_TLS_PIN_TEST"
    monkeypatch.setenv(secret_name, "test-only-password")
    monkeypatch.setattr(
        "backend.app.integrations.postgres_connector._lookup_host_addresses",
        lambda host, timeout_seconds=3: ["8.8.8.8"],
    )
    options, _, _ = _connection_options(
            {
                "host": "source.example",
                "database": "warehouse",
                "username": "readonly",
                "secret_reference": "warehouse",
                "table": "public.requests",
            },
            {"source.example"},
            secret_name,
            "ETL_SOURCE_SECRET_",
            5,
            set(),
            "verify-full",
            "/trusted/source-ca.pem",
    )
    assert options["host"] == "source.example"
    assert options["hostaddr"] == "8.8.8.8"
    assert options["sslmode"] == "verify-full"
    assert options["sslrootcert"] == "/trusted/source-ca.pem"


def test_resolved_host_policy_covers_ipv4_ipv6_and_mixed_dns(monkeypatch):
        monkeypatch.setattr(
            "backend.app.integrations.postgres_connector._lookup_host_addresses",
            lambda host, timeout_seconds=3: ["10.2.3.4"],
        )
        with pytest.raises(ConnectorConfigurationError, match="restricted"):
            validate_resolved_host_addresses("private.example")
        assert validate_resolved_host_addresses(
            "private.example",
            allow_private=True,
        ) == ["10.2.3.4"]

        monkeypatch.setattr(
            "backend.app.integrations.postgres_connector._lookup_host_addresses",
            lambda host, timeout_seconds=3: [
                "8.8.8.8",
                "169.254.169.254",
            ],
        )
        with pytest.raises(ConnectorConfigurationError, match="metadata"):
            validate_resolved_host_addresses(
                "mixed.example",
                allow_private=True,
            )

        for address in ("127.0.0.1", "::1", "fe80::1"):
            monkeypatch.setattr(
                "backend.app.integrations.postgres_connector._lookup_host_addresses",
                lambda host, timeout_seconds=3, address=address: [address],
            )
            with pytest.raises(ConnectorConfigurationError, match="restricted"):
                validate_resolved_host_addresses(address)


def test_dns_resolution_timeout_terminates_lookup_process(monkeypatch):
    from backend.app.integrations import postgres_connector

    monkeypatch.setattr(
        postgres_connector,
        "_DNS_RESOLVER_SCRIPT",
        "import time; time.sleep(30)",
    )
    started = time.monotonic()
    with pytest.raises(
        ConnectorConfigurationError,
        match="host resolution timed out",
    ):
        postgres_connector._lookup_host_addresses(
            "slow.example",
            timeout_seconds=0.1,
        )
    assert time.monotonic() - started < 2


def test_dns_resolver_does_not_inherit_source_secrets(monkeypatch):
    from backend.app.integrations import postgres_connector

    marker = "test-only-source-secret"
    monkeypatch.setenv("ETL_SOURCE_SECRET_DNS_TEST", marker)
    monkeypatch.setattr(
        postgres_connector,
        "_DNS_RESOLVER_SCRIPT",
        "import json, os; print(json.dumps([os.getenv("
        "'ETL_SOURCE_SECRET_DNS_TEST', 'absent')]))",
    )
    assert postgres_connector._lookup_host_addresses(
        "source.example",
        timeout_seconds=2,
    ) == ["absent"]


def test_connector_connection_error_redacts_source_secret(monkeypatch):
        marker = "never-show-this-source-password"
        secret_name = "ETL_SOURCE_SECRET_REDACTION_TEST"
        monkeypatch.setenv(secret_name, marker)
        monkeypatch.setattr(
            "backend.app.integrations.postgres_connector._lookup_host_addresses",
            lambda host, timeout_seconds=3: ["8.8.8.8"],
        )
        monkeypatch.setattr(
            "backend.app.integrations.postgres_connector.psycopg.connect",
            lambda **kwargs: (_ for _ in ()).throw(
                psycopg.OperationalError(f"failure containing {marker}")
            ),
        )
        with pytest.raises(ConnectorConfigurationError) as error:
            connector_test(
                {
                    "host": "source.example",
                    "database": "warehouse",
                    "username": "readonly",
                    "secret_reference": "warehouse",
                },
                {"source.example"},
                secret_environment_variable=secret_name,
            )
        assert marker not in str(error.value)
        assert error.value.__cause__ is None


def test_connector_timeout_waits_for_a_real_postgres_handshake(monkeypatch):
        accepted = threading.Event()

        class SlowPostgresHandshake(socketserver.BaseRequestHandler):
            def handle(self):
                accepted.set()
                self.request.recv(128)
                time.sleep(2)

        class SlowServer(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        secret_name = "ETL_SOURCE_SECRET_TIMEOUT_TEST"
        monkeypatch.setenv(secret_name, "timeout-test-password")
        with SlowServer(("127.0.0.1", 0), SlowPostgresHandshake) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            started = time.monotonic()
            with pytest.raises(ConnectorConfigurationError, match="connection test failed"):
                connector_test(
                    {
                        "host": "127.0.0.1",
                        "port": server.server_address[1],
                        "database": "warehouse",
                        "username": "readonly",
                        "secret_reference": "timeout",
                    },
                    {"127.0.0.1"},
                    secret_environment_variable=secret_name,
                    timeout_seconds=1,
                    allow_private_hosts={"127.0.0.1"},
                    sslmode="disable",
                )
            assert accepted.wait(1)
            assert time.monotonic() - started < 2.5
            server.shutdown()
            worker.join(timeout=1)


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

    job.status = "pending"
    transition_import(job, "cancelled")
    with pytest.raises(InvalidImportTransition):
        transition_import(job, "extracting")


@pytest.mark.parametrize(
    "failure_stage",
    ["extracting", "validating", "transforming", "loading"],
)
def test_csv_pipeline_stage_failure_is_persisted_as_failed(
    etl_db,
    monkeypatch,
    failure_stage,
):
    import backend.app.data_ingestion.service as service
    from backend.app.models import BusinessRequest, ImportJob

    client, SessionLocal = etl_db
    registration = register(
        client,
        f"Failure tenant {uuid4().hex}",
        f"failure-{uuid4().hex}@etl.example",
    )
    assert registration.status_code == 201
    tenant_id = UUID(registration.json()["user"]["tenant_id"])
    user_id = UUID(registration.json()["user"]["id"])

    def fail(*args, **kwargs):
        raise RuntimeError(f"injected {failure_stage} failure")

    if failure_stage == "extracting":
        monkeypatch.setattr(service, "extract_csv", fail)
    elif failure_stage == "validating":
        monkeypatch.setattr(service, "transform_and_validate", fail)
    else:
        original_transition = service.transition_import

        def fail_transition(job, next_status):
            if next_status == failure_stage:
                fail()
            return original_transition(job, next_status)

        monkeypatch.setattr(service, "transition_import", fail_transition)

    db = SessionLocal()
    try:
        job = service.run_csv_import(
            db,
            tenant_id,
            user_id,
            "failure.csv",
            b"title,description\nValid,Description\n",
            {"title": "title", "description": "description"},
            "purchase_request",
            100,
        )
        assert job.status == "failed"
        assert job.completed_at is not None
        assert job.error_summary["message"] == (
            f"injected {failure_stage} failure"
        )
        assert db.scalar(
            select(BusinessRequest.id).where(
                BusinessRequest.tenant_id == tenant_id,
            )
        ) is None
        stored_job = db.get(ImportJob, job.id)
        assert stored_job.status == "failed"
    finally:
        db.close()


def test_rejected_row_count_counts_rows_not_field_errors(etl_db):
    from backend.app.data_ingestion.service import run_csv_import
    from backend.app.models import ImportError, ImportJob

    client, SessionLocal = etl_db
    registration = register(
        client,
        f"Rejected rows tenant {uuid4().hex}",
        f"rejected-{uuid4().hex}@etl.example",
    )
    assert registration.status_code == 201
    tenant_id = UUID(registration.json()["user"]["tenant_id"])
    user_id = UUID(registration.json()["user"]["id"])

    db = SessionLocal()
    try:
        job = run_csv_import(
            db,
            tenant_id,
            user_id,
            "invalid.csv",
            b"title,description\n,\n",
            {"title": "title", "description": "description"},
            "purchase_request",
            100,
        )
        errors = db.scalars(
            select(ImportError).where(ImportError.import_id == job.id)
        ).all()
        assert job.status == "completed_with_errors"
        assert job.total_rows == 1
        assert job.valid_rows == 0
        assert job.rejected_rows == 1
        assert len(errors) == 2
        assert job.error_summary["total_errors"] == 2
        assert db.get(ImportJob, job.id).rejected_rows == 1
    finally:
        db.close()


def test_canonical_request_type_aliases():
    from backend.app.data_ingestion.csv_etl import canonical_request_type

    assert canonical_request_type("purchase") == "purchase_request"
    assert canonical_request_type("purchase_request") == "purchase_request"
    assert canonical_request_type("customer complaint") == "customer_complaint"
    with pytest.raises(ValueError):
        canonical_request_type("unknown_category")


def test_real_postgres_extraction_and_loading(postgres_url, monkeypatch):
    from backend.app.data_ingestion.service import run_database_import
    from backend.app.models import BusinessRequest, Integration

    parsed = urlparse(postgres_url)
    secret_name = f"ETL_SOURCE_SECRET_M3_{uuid4().hex.upper()}"
    with temporary_source_table(postgres_url) as source_table:
        admin_secret = f"ETL_SOURCE_SECRET_M3_ADMIN_{uuid4().hex.upper()}"
        monkeypatch.setenv(admin_secret, unquote(parsed.password or ""))
        with pytest.raises(
            ConnectorConfigurationError,
            match="write access|least-privilege read-only",
        ):
            connector_test(
                {
                    "host": parsed.hostname,
                    "port": parsed.port or 5432,
                    "database": parsed.path.lstrip("/"),
                    "username": parsed.username,
                    "table": source_table,
                    "secret_reference": "admin",
                },
                {parsed.hostname},
                secret_environment_variable=admin_secret,
                allow_private_hosts={parsed.hostname},
                sslmode="disable",
            )
        with postgres_tenant(postgres_url, "PostgreSQL source") as (tenant_id, user_id):
            with postgres_readonly_role(postgres_url, source_table) as (
                source_user,
                password,
            ):
                monkeypatch.setenv(secret_name, password)
                config = {
                    "host": parsed.hostname,
                    "port": parsed.port or 5432,
                    "database": parsed.path.lstrip("/"),
                    "username": source_user,
                    "table": source_table,
                    "secret_reference": "warehouse",
                }
                source_settings = {
                    "secret_environment_variable": secret_name,
                    "source_secret_prefix": "ETL_SOURCE_SECRET_",
                    "allow_private_hosts": {parsed.hostname},
                    "sslmode": "disable",
                }
                connection_report = connector_test(
                    config,
                    {parsed.hostname},
                    **source_settings,
                )
                assert connection_report["transaction_read_only"] is True
                assert connection_report["source_table_role_checked"] is True
                from backend.app.integrations.postgres_connector import (
                    extract_postgres_table,
                )
                selected_headers, selected_rows = extract_postgres_table(
                    config,
                    {parsed.hostname},
                    **source_settings,
                    columns=("title",),
                )
                assert selected_headers == ["title"]
                assert len(selected_rows) == 1

                engine = create_engine(postgres_url)
                session_factory = sessionmaker(
                    bind=engine,
                    autoflush=False,
                    autocommit=False,
                )
                db = session_factory()
                try:
                    integration = Integration(
                        tenant_id=tenant_id,
                        name="Test PostgreSQL Source",
                        provider="postgresql",
                        status="connected",
                        secret_reference="warehouse",
                        config=config,
                    )
                    db.add(integration)
                    db.flush()
                    mapping = {
                        "title": "title",
                        "description": "description",
                        "amount": "amount",
                        "currency": "currency",
                        "external_request_id": "external_request_id",
                    }
                    job = run_database_import(
                        db,
                        tenant_id,
                        user_id,
                        integration,
                        mapping,
                        "purchase_request",
                        100,
                        {parsed.hostname},
                        "ETL_SOURCE_SECRET_",
                        secret_name,
                        "disable",
                        None,
                        allow_private_hosts={parsed.hostname},
                    )
                    assert job.status == "completed", job.error_summary
                    assert job.inserted_rows == 1

                    repeated = run_database_import(
                        db,
                        tenant_id,
                        user_id,
                        integration,
                        mapping,
                        "purchase_request",
                        100,
                        {parsed.hostname},
                        "ETL_SOURCE_SECRET_",
                        secret_name,
                        "disable",
                        None,
                        allow_private_hosts={parsed.hostname},
                    )
                    assert repeated.status == "completed"
                    assert repeated.inserted_rows == 0
                    assert repeated.skipped_rows == 1
                    loaded = db.scalars(
                        select(BusinessRequest).where(
                            BusinessRequest.tenant_id == tenant_id,
                        )
                    ).all()
                    assert len(loaded) == 1
                    assert loaded[0].payload["title"] == "PG Laptop"
                    assert loaded[0].import_identity_key is not None
                finally:
                    db.close()
                    engine.dispose()

                with psycopg.connect(postgres_url) as connection:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            sql.SQL(
                                "INSERT INTO {} "
                                "(title, description, amount, currency, "
                                "external_request_id) "
                                "VALUES (%s, %s, %s, %s, %s)"
                            ).format(sql.Identifier("public", source_table)),
                            (
                                "Second row",
                                "Beyond the configured limit",
                                "1",
                                "USD",
                                "request-002",
                            ),
                        )
                with pytest.raises(
                    ConnectorConfigurationError,
                    match="exceeds the configured row limit",
                ):
                    extract_postgres_table(
                        config,
                        {parsed.hostname},
                        max_rows=1,
                        **source_settings,
                        columns=("title",),
                    )


def test_postgres_source_table_cleanup_runs_after_operation_failure(postgres_url):
    with pytest.raises(RuntimeError, match="intentional import failure"):
        with temporary_source_table(postgres_url) as table_name:
            raise RuntimeError("intentional import failure")

    with psycopg.connect(postgres_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT to_regclass(%s)",
                (f"public.{table_name}",),
            )
            assert cursor.fetchone()[0] is None


def test_real_postgres_tenant_isolation_and_cross_tenant_access(
    postgres_url,
    postgres_api,
    monkeypatch,
):
    with cleanup_postgres_tenants(postgres_url) as track_tenant:
        tenant_a = register(
            postgres_api,
            f"PG Tenant A {uuid4().hex}",
            f"a-{uuid4().hex}@etl.example",
        )
        if tenant_a.status_code == 201:
            track_tenant(UUID(tenant_a.json()["user"]["tenant_id"]))
        tenant_b = register(
            postgres_api,
            f"PG Tenant B {uuid4().hex}",
            f"b-{uuid4().hex}@etl.example",
        )
        if tenant_b.status_code == 201:
            track_tenant(UUID(tenant_b.json()["user"]["tenant_id"]))
        assert tenant_a.status_code == tenant_b.status_code == 201, (
            tenant_a.text,
            tenant_b.text,
        )

        tenant_a_id = UUID(tenant_a.json()["user"]["tenant_id"])
        tenant_b_id = UUID(tenant_b.json()["user"]["tenant_id"])

        env_name = f"ETL_SOURCE_SECRET_TENANT_B_{uuid4().hex.upper()}"
        monkeypatch.setenv(env_name, "test-only-source-password")
        configure_test_secret(
            monkeypatch,
            integrations_routes,
            tenant_b_id,
            "warehouse",
            env_name,
        )

        created = postgres_api.post(
            "/api/v1/integrations",
            headers=headers(tenant_b),
            json={
                "name": f"Tenant B Source {uuid4().hex}",
                "provider": "postgresql",
                "secret_reference": "warehouse",
                "config": {
                    "host": "db",
                    "database": "m3_test",
                    "username": "readonly",
                    "table": "public.purchase_requests",
                },
            },
        )
        assert created.status_code == 201
        integration_id = created.json()["id"]

        with psycopg.connect(postgres_url) as connection:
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
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                            now(),now(),now())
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

        headers_a = headers(tenant_a)
        headers_b = headers(tenant_b)
        assert postgres_api.get(
            "/api/v1/imports",
            headers=headers_a,
        ).json() == []
        assert len(postgres_api.get(
            "/api/v1/imports",
            headers=headers_b,
        ).json()) == 1
        assert postgres_api.get(
            f"/api/v1/imports/{job_id}",
            headers=headers_a,
        ).status_code == 404
        assert postgres_api.get(
            f"/api/v1/imports/{job_id}/errors",
            headers=headers_a,
        ).status_code == 404
        assert postgres_api.post(
            f"/api/v1/imports/{job_id}/retry",
            headers=headers_a,
        ).status_code == 404
        assert postgres_api.post(
            f"/api/v1/imports/{job_id}/cancel",
            headers=headers_a,
        ).status_code == 404
        assert postgres_api.get(
            f"/api/v1/integrations/{integration_id}",
            headers=headers_a,
        ).status_code == 404
        assert postgres_api.post(
            f"/api/v1/integrations/{integration_id}/test",
            headers=headers_a,
        ).status_code == 404
        assert postgres_api.post(
            "/api/v1/imports",
            headers=headers_a,
            data={
                "request_type": "purchase_request",
                "integration_id": integration_id,
            },
        ).status_code == 404


def test_real_postgres_tenant_scoped_import_uniqueness_and_rollback(postgres_url):
    barrier = threading.Barrier(2)
    identity_key = "a" * 64

    def competing_insert(tenant_id, user_id):
        connection = psycopg.connect(postgres_url)
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = '5000ms'")
                barrier.wait(timeout=3)
                try:
                    cursor.execute(
                        """
                        INSERT INTO business_requests (
                            id, tenant_id, submitted_by, request_type, status,
                            payload, import_identity_key, created_at, updated_at
                        )
                        VALUES (
                            %s,%s,%s,'financial_transaction','submitted',
                            '{}'::jsonb,%s,now(),now()
                        )
                        """,
                        (uuid4(), tenant_id, user_id, identity_key),
                    )
                    connection.commit()
                    return "inserted"
                except psycopg.errors.UniqueViolation as error:
                    constraint = error.diag.constraint_name
                    connection.rollback()
                    if constraint != (
                        "uq_business_requests_tenant_type_import_identity"
                    ):
                        raise
                    return "duplicate"
        finally:
            connection.close()

    with postgres_tenant(postgres_url, "Concurrent tenant A") as (
        tenant_a,
        user_a,
    ):
        with postgres_tenant(postgres_url, "Concurrent tenant B") as (
            tenant_b,
            user_b,
        ):
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                futures = [
                    pool.submit(competing_insert, tenant_a, user_a)
                    for _ in range(2)
                ]
                outcomes = [future.result(timeout=8) for future in futures]
            assert sorted(outcomes) == ["duplicate", "inserted"]

            def insert_other_scope(tenant_id, user_id, request_type):
                with psycopg.connect(postgres_url) as connection:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            """
                            INSERT INTO business_requests (
                                id, tenant_id, submitted_by, request_type, status,
                                payload, import_identity_key, created_at, updated_at
                            )
                            VALUES (%s,%s,%s,%s,'submitted','{}'::jsonb,%s,now(),now())
                            """,
                            (
                                uuid4(),
                                tenant_id,
                                user_id,
                                request_type,
                                identity_key,
                            ),
                        )

            insert_other_scope(tenant_b, user_b, "financial_transaction")
            insert_other_scope(tenant_a, user_a, "purchase_request")
            with psycopg.connect(postgres_url) as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        SELECT count(*) FROM business_requests
                        WHERE import_identity_key = %s
                        """,
                        (identity_key,),
                    )
                    assert cursor.fetchone()[0] == 3


def test_real_postgres_identical_events_without_identity_are_retained(postgres_url):
    from backend.app.data_ingestion.service import run_csv_import
    from backend.app.models import BusinessRequest

    content = (
        b"title,description,affected_service,severity\n"
        b"Same event,Same event description,api,medium\n"
        b"Same event,Same event description,api,medium\n"
    )
    with postgres_tenant(postgres_url, "No identity events") as (
        tenant_id,
        user_id,
    ):
        engine = create_engine(postgres_url)
        db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
        try:
            job = run_csv_import(
                db,
                tenant_id,
                user_id,
                "identical.csv",
                content,
                {"title": "title", "description": "description", "affected_service": "affected_service", "severity": "severity"},
                "operational_issue",
                100,
            )
            assert job.status == "completed"
            assert job.inserted_rows == 2
            assert job.skipped_rows == 0
            loaded = db.scalars(
                select(BusinessRequest).where(
                    BusinessRequest.tenant_id == tenant_id,
                )
            ).all()
            assert len(loaded) == 2
            assert all(item.import_identity_key is None for item in loaded)
        finally:
            db.close()
            engine.dispose()


def test_real_postgres_natural_identity_is_tenant_scoped(postgres_url):
    from backend.app.data_ingestion.service import run_csv_import
    from backend.app.models import BusinessRequest

    content = (
        b"external_id,title,description,transaction_reference,counterparty,amount,currency\n"
        b"txn-100,Payment,Vendor payment,txn-ref-100,Vendor,100,USD\n"
    )
    mapping = {
        "external_id": "external_transaction_id",
        "title": "title",
        "description": "description",
        "transaction_reference": "transaction_reference",
        "counterparty": "counterparty",
        "amount": "amount",
        "currency": "currency",
    }
    with postgres_tenant(postgres_url, "Identity tenant A") as (
        tenant_a,
        user_a,
    ):
        with postgres_tenant(postgres_url, "Identity tenant B") as (
            tenant_b,
            user_b,
        ):
            engine = create_engine(postgres_url)
            session_factory = sessionmaker(
                bind=engine,
                autoflush=False,
                autocommit=False,
            )
            try:
                db = session_factory()
                first = run_csv_import(
                    db,
                    tenant_a,
                    user_a,
                    "first.csv",
                    content,
                    mapping,
                    "financial_transaction",
                    100,
                )
                repeated = run_csv_import(
                    db,
                    tenant_a,
                    user_a,
                    "repeat.csv",
                    content,
                    mapping,
                    "financial_transaction",
                    100,
                )
                other_tenant = run_csv_import(
                    db,
                    tenant_b,
                    user_b,
                    "other-tenant.csv",
                    content,
                    mapping,
                    "financial_transaction",
                    100,
                )
                assert first.inserted_rows == 1
                assert repeated.inserted_rows == 0
                assert repeated.skipped_rows == 1
                assert other_tenant.inserted_rows == 1

                category_content = (
                    b"external_id,title,description,customer_reference,product_or_service\n"
                    b"txn-100,Complaint,Customer complaint,customer-100,service\n"
                )
                other_category = run_csv_import(
                    db,
                    tenant_a,
                    user_a,
                    "other-category.csv",
                    category_content,
                    {
                        "external_id": "external_ticket_id",
                        "title": "title",
                        "description": "description",
                        "customer_reference": "customer_reference",
                        "product_or_service": "product_or_service",
                    },
                    "customer_complaint",
                    100,
                )
                assert other_category.inserted_rows == 1
                assert db.scalar(
                    select(BusinessRequest.id).where(
                        BusinessRequest.tenant_id == tenant_a,
                        BusinessRequest.request_type == "customer_complaint",
                    )
                ) is not None
                db.close()
            finally:
                engine.dispose()


def test_real_postgres_legacy_identity_backfill_is_scoped_and_idempotent(
    postgres_url,
):
    from backend.app.data_ingestion.csv_etl import transform_and_validate

    migration = load_identity_recovery_migration()
    with postgres_tenant(postgres_url, "Backfill tenant A") as (
        tenant_a,
        user_a,
    ):
        with postgres_tenant(postgres_url, "Backfill tenant B") as (
            tenant_b,
            user_b,
        ):
            engine = create_engine(postgres_url)
            try:
                with psycopg.connect(postgres_url) as connection:
                    with connection.cursor() as cursor:
                        purchase_a, fingerprint_a = insert_legacy_business_request(
                            cursor,
                            tenant_a,
                            user_a,
                            "purchase_request",
                            {
                                "title": "Laptop",
                                "description": "Work laptop",
                                "external_request_id": " legacy-1 ",
                            },
                        )
                        purchase_b, _ = insert_legacy_business_request(
                            cursor,
                            tenant_b,
                            user_b,
                            "purchase_request",
                            {
                                "title": "Laptop",
                                "description": "Work laptop",
                                "external_request_id": "legacy-1",
                            },
                        )
                        complaint, _ = insert_legacy_business_request(
                            cursor,
                            tenant_a,
                            user_a,
                            "customer_complaint",
                            {
                                "title": "Complaint",
                                "description": "Customer complaint",
                                "external_ticket_id": "legacy-1",
                            },
                        )
                        vendor_invoice, _ = insert_legacy_business_request(
                            cursor,
                            tenant_a,
                            user_a,
                            "vendor_invoice",
                            {
                                "title": "Invoice",
                                "description": "Vendor invoice",
                                "vendor_id": "vendor-1",
                                "invoice_number": "invoice-1",
                            },
                        )
                        missing_identity, _ = insert_legacy_business_request(
                            cursor,
                            tenant_a,
                            user_a,
                            "operational_issue",
                            {
                                "title": "Incident",
                                "description": "No external incident id",
                            },
                        )
                        invalid_payload, _ = insert_legacy_business_request(
                            cursor,
                            tenant_a,
                            user_a,
                            "financial_transaction",
                            ["not", "an", "object"],
                        )

                with engine.begin() as connection:
                    result = migration.backfill_legacy_identity_keys(connection)
                assert result == {
                    "backfilled": 4,
                    "already_present": 0,
                    "missing": 1,
                    "invalid": 1,
                }

                headers_list = [
                    "external_request_id",
                    "title",
                    "description",
                    "amount",
                    "currency",
                ]
                valid, errors = transform_and_validate(
                    headers_list,
                    [{
                        "row_number": 2,
                        "values": {
                            "external_request_id": "legacy-1",
                            "title": "Laptop",
                            "description": "Work laptop",
                            "amount": "250",
                            "currency": "USD",
                        },
                    }],
                    {
                        "external_request_id": "external_request_id",
                        "title": "title",
                        "description": "description",
                        "amount": "amount",
                        "currency": "currency",
                    },
                    "purchase_request",
                )
                assert not errors

                with psycopg.connect(postgres_url) as connection:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            """
                            SELECT id, import_identity_key, import_fingerprint
                            FROM business_requests
                            WHERE id = ANY(%s)
                            """,
                            ([
                                purchase_a,
                                purchase_b,
                                complaint,
                                vendor_invoice,
                                missing_identity,
                                invalid_payload,
                            ],),
                        )
                        loaded = {
                            row[0]: (row[1], row[2])
                            for row in cursor.fetchall()
                        }

                purchase_key = loaded[purchase_a][0]
                assert purchase_key == valid[0]["identity_key"]
                assert loaded[purchase_b][0] == purchase_key
                assert loaded[complaint][0] != purchase_key
                assert loaded[vendor_invoice][0] is not None
                assert loaded[missing_identity][0] is None
                assert loaded[invalid_payload][0] is None
                assert loaded[purchase_a][1] == fingerprint_a

                with engine.begin() as connection:
                    rerun = migration.backfill_legacy_identity_keys(connection)
                assert rerun == {
                    "backfilled": 0,
                    "already_present": 4,
                    "missing": 1,
                    "invalid": 1,
                }
            finally:
                engine.dispose()


def test_real_postgres_legacy_identity_collision_fails_without_updates(
    postgres_url,
):
    from backend.app.models import BusinessRequest

    migration = load_identity_recovery_migration()
    with postgres_tenant(postgres_url, "Backfill collision") as (
        tenant_id,
        user_id,
    ):
        engine = create_engine(postgres_url)
        try:
            with psycopg.connect(postgres_url) as connection:
                with connection.cursor() as cursor:
                    first, _ = insert_legacy_business_request(
                        cursor,
                        tenant_id,
                        user_id,
                        "financial_transaction",
                        {
                            "title": "Payment",
                            "description": "Vendor payment",
                            "external_transaction_id": "legacy-duplicate",
                        },
                    )
                    second, _ = insert_legacy_business_request(
                        cursor,
                        tenant_id,
                        user_id,
                        "financial_transaction",
                        {
                            "title": "Payment copy",
                            "description": "Duplicate legacy payment",
                            "external_transaction_id": "legacy-duplicate",
                        },
                    )

            with engine.begin() as connection:
                with pytest.raises(RuntimeError, match="identity collisions") as error:
                    migration.backfill_legacy_identity_keys(connection)
                expected_ids = ",".join(sorted((str(first), str(second))))
                assert expected_ids in str(error.value)
                assert connection.scalars(
                    select(BusinessRequest.import_identity_key).where(
                        BusinessRequest.id.in_([first, second])
                    )
                ).all() == [None, None]
        finally:
            engine.dispose()


def test_real_postgres_partial_load_invalid_duplicate_and_retry(postgres_url):
    from backend.app.data_ingestion.service import run_csv_import
    from backend.app.models import BusinessRequest

    content = (
        b"external_id,title,description,amount,currency,transaction_reference,counterparty\n"
        b"invoice-1,Valid Request,Valid description,100,USD,tx-1,Vendor\n"
        b"invoice-2,,Missing title,200,USD,tx-2,Vendor\n"
    )
    mapping = {
        "external_id": "external_transaction_id",
        "title": "title",
        "description": "description",
        "amount": "amount",
        "currency": "currency",
        "transaction_reference": "transaction_reference",
        "counterparty": "counterparty",
    }
    with postgres_tenant(postgres_url, "Partial load") as (
        tenant_id,
        user_id,
    ):
        engine = create_engine(postgres_url)
        session_factory = sessionmaker(
            bind=engine,
            autoflush=False,
            autocommit=False,
        )
        db = session_factory()
        try:
            job = run_csv_import(
                db,
                tenant_id,
                user_id,
                "partial.csv",
                content,
                mapping,
                "financial_transaction",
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
                mapping,
                "financial_transaction",
                100,
                retry_of_id=job.id,
            )
            assert retry.retry_of_id == job.id
            assert retry.status == "completed_with_errors"
            assert retry.inserted_rows == 0
            assert retry.skipped_rows == 1
            assert retry.rejected_rows == 1
            loaded = db.scalars(
                select(BusinessRequest).where(
                    BusinessRequest.tenant_id == tenant_id,
                )
            ).all()
            assert len(loaded) == 1
        finally:
            db.close()
            engine.dispose()


def test_real_postgres_non_identity_integrity_failure_is_not_skipped(postgres_url):
    from sqlalchemy import event

    from backend.app.data_ingestion.service import run_csv_import
    from backend.app.models import BusinessRequest

    def break_foreign_key(mapper, connection, target):
        if target.payload.get("title") == "FORCE_FOREIGN_KEY_FAILURE":
            target.submitted_by = uuid4()

    with postgres_tenant(postgres_url, "Nonduplicate integrity") as (
        tenant_id,
        user_id,
    ):
        engine = create_engine(postgres_url)
        db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
        event.listen(BusinessRequest, "before_insert", break_foreign_key)
        try:
            job = run_csv_import(
                db,
                tenant_id,
                user_id,
                "foreign-key.csv",
                b"title,description,amount,currency\nFORCE_FOREIGN_KEY_FAILURE,Valid description,100,USD\n",
                {"title": "title", "description": "description", "amount": "amount", "currency": "currency"},
                "purchase_request",
                100,
            )
            assert job.status == "failed"
            assert job.skipped_rows == 0
            assert job.inserted_rows == 0
            assert db.scalar(
                select(BusinessRequest.id).where(
                    BusinessRequest.tenant_id == tenant_id,
                )
            ) is None
        finally:
            event.remove(BusinessRequest, "before_insert", break_foreign_key)
            db.close()
            engine.dispose()


def test_real_postgres_trigger_failure_rolls_back_and_cleans_up(postgres_url):
    from backend.app.data_ingestion.service import run_csv_import
    from backend.app.models import BusinessRequest

    suffix = uuid4().hex
    trigger_name = f"m3_fail_{suffix}"
    function_name = f"m3_fail_fn_{suffix}"
    trigger_identifier = sql.Identifier(trigger_name)
    function_identifier = sql.Identifier("public", function_name)

    with postgres_tenant(postgres_url, "Rollback") as (tenant_id, user_id):
        created_trigger = False
        engine = create_engine(postgres_url)
        db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
        try:
            with psycopg.connect(postgres_url) as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        sql.SQL(
                            """
                            CREATE FUNCTION {}() RETURNS trigger
                            LANGUAGE plpgsql AS $$
                            BEGIN
                                IF NEW.payload->>'title' = 'ROLLBACK_ME' THEN
                                    RAISE EXCEPTION 'intentional isolated test failure';
                                END IF;
                                RETURN NEW;
                            END;
                            $$
                            """
                        ).format(function_identifier)
                    )
                    cursor.execute(
                        sql.SQL(
                            "CREATE TRIGGER {} BEFORE INSERT ON business_requests "
                            "FOR EACH ROW EXECUTE FUNCTION {}()"
                        ).format(trigger_identifier, function_identifier)
                    )
            created_trigger = True

            job = run_csv_import(
                db,
                tenant_id,
                user_id,
                "rollback.csv",
                b"title,description,amount,currency\nROLLBACK_ME,Rollback description,100,USD\n",
                {"title": "title", "description": "description", "amount": "amount", "currency": "currency"},
                "purchase_request",
                100,
            )
            assert job.status == "failed"
            assert job.inserted_rows == 0
            assert job.skipped_rows == 0
            assert db.scalar(
                select(BusinessRequest.id).where(
                    BusinessRequest.tenant_id == tenant_id,
                )
            ) is None
        finally:
            db.close()
            engine.dispose()
            if created_trigger:
                with psycopg.connect(postgres_url) as connection:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            sql.SQL(
                                "DROP TRIGGER IF EXISTS {} ON business_requests"
                            ).format(trigger_identifier)
                        )
                        cursor.execute(
                            sql.SQL("DROP FUNCTION IF EXISTS {}()").format(
                                function_identifier
                            )
                        )


def test_real_postgres_retry_requires_upload_and_is_concurrency_safe(
    postgres_url,
    postgres_api,
):
    from backend.app.models import BusinessRequest, ImportJob

    with cleanup_postgres_tenants(postgres_url) as track_tenant:
        registration = register(
            postgres_api,
            f"Retry tenant {uuid4().hex}",
            f"retry-{uuid4().hex}@etl.example",
        )
        assert registration.status_code == 201, registration.text
        tenant_id = UUID(registration.json()["user"]["tenant_id"])
        user_id = UUID(registration.json()["user"]["id"])
        track_tenant(tenant_id)
        auth = headers(registration)
        failed_job_id = uuid4()
        with psycopg.connect(postgres_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO import_jobs (
                        id, tenant_id, created_by, source_type, source_name, status,
                        mapping, request_type, source_metadata, total_rows, valid_rows,
                        inserted_rows, skipped_rows, rejected_rows, error_summary,
                        started_at, completed_at, created_at, updated_at
                    )
                    VALUES (%s,%s,%s,'csv','failed.csv','failed','{}','purchase_request',
                            '{}',1,0,0,0,0,'{}',now(),now(),now(),now())
                    """,
                    (
                        failed_job_id,
                        tenant_id,
                        user_id,
                    ),
                )

        missing_upload = postgres_api.post(
            f"/api/v1/imports/{failed_job_id}/retry",
            headers=auth,
        )
        assert missing_upload.status_code == 422
        assert missing_upload.json()["detail"] == (
            "Retry requires a replacement CSV upload"
        )

        content = (
            b"external_id,title,description,amount,currency\n"
            b"retry-001,Retry request,Retry description,100,USD\n"
        )
        mapping = json.dumps({
            "external_id": "external_request_id",
            "title": "title",
            "description": "description",
            "amount": "amount",
            "currency": "currency",
        })
        invalid_category = postgres_api.post(
            f"/api/v1/imports/{failed_job_id}/retry",
            headers=auth,
            files={
                "file": (
                    "replacement.csv",
                    io.BytesIO(content),
                    "text/csv",
                ),
            },
            data={
                "request_type": "not_a_request_category",
                "mapping": mapping,
            },
        )
        assert invalid_category.status_code == 422
        assert "request_type must be one of" in invalid_category.json()["detail"]

        def retry_once():
            return postgres_api.post(
                f"/api/v1/imports/{failed_job_id}/retry",
                headers=auth,
                files={
                    "file": (
                        "replacement.csv",
                        io.BytesIO(content),
                        "text/csv",
                    ),
                },
                data={
                    "request_type": "purchase_request",
                    "mapping": mapping,
                },
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: retry_once(), range(2)))
        assert [response.status_code for response in responses] == [200, 200]
        reports = [response.json() for response in responses]
        assert reports[0]["id"] == reports[1]["id"]
        assert reports[0]["retry_of_id"] == str(failed_job_id)

        with psycopg.connect(postgres_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT count(*) FROM import_jobs WHERE retry_of_id = %s",
                    (failed_job_id,),
                )
                assert cursor.fetchone()[0] == 1
        engine = create_engine(postgres_url)
        db = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
        try:
            requests = db.scalars(
                select(BusinessRequest).where(
                    BusinessRequest.tenant_id == tenant_id,
                )
            ).all()
            assert len(requests) == 1
            retry_job = db.get(ImportJob, UUID(reports[0]["id"]))
            assert retry_job.status == "completed"
        finally:
            db.close()
            engine.dispose()


def test_real_postgres_cancelled_job_cannot_be_retried(
    postgres_url,
    postgres_api,
):
    with cleanup_postgres_tenants(postgres_url) as track_tenant:
        registration = register(
            postgres_api,
            f"Cancelled tenant {uuid4().hex}",
            f"cancel-{uuid4().hex}@etl.example",
        )
        assert registration.status_code == 201, registration.text
        tenant_id = UUID(registration.json()["user"]["tenant_id"])
        user_id = UUID(registration.json()["user"]["id"])
        track_tenant(tenant_id)
        job_id = uuid4()
        with psycopg.connect(postgres_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO import_jobs (
                        id, tenant_id, created_by, source_type, source_name, status,
                        mapping, request_type, source_metadata, total_rows, valid_rows,
                        inserted_rows, skipped_rows, rejected_rows, error_summary,
                        started_at, created_at, updated_at
                    )
                    VALUES (%s,%s,%s,'csv','pending.csv','pending','{}',
                            'purchase_request','{}',0,0,0,0,0,'{}',now(),now(),now())
                    """,
                    (job_id, tenant_id, user_id),
                )

        auth = headers(registration)
        cancelled = postgres_api.post(
            f"/api/v1/imports/{job_id}/cancel",
            headers=auth,
        )
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
        retry = postgres_api.post(
            f"/api/v1/imports/{job_id}/retry",
            headers=auth,
            files={
                "file": (
                    "replacement.csv",
                    io.BytesIO(b"title,description\nA,B\n"),
                    "text/csv",
                ),
            },
        )
        assert retry.status_code == 409
        assert postgres_api.get(
            f"/api/v1/imports/{job_id}",
            headers=auth,
        ).json()["status"] == "cancelled"


CSV_CASES = [
    ("purchase_request", "title,description,amount,currency,external_request_id\nLaptop,Work,20,usd,p1\n", {"title": "title", "description": "description", "amount": "amount", "currency": "currency", "external_request_id": "external_request_id"}, None),
    ("customer_complaint", "title,description,customer_reference,product_or_service,external_ticket_id\nIssue,Text,c1,device,t1\n", {"title": "title", "description": "description", "customer_reference": "customer_reference", "product_or_service": "product_or_service", "external_ticket_id": "external_ticket_id"}, {"customer_reference", "product_or_service"}),
    ("financial_transaction", "title,description,transaction_reference,counterparty,amount,currency,external_transaction_id\nRefund,Text,tr1,Vendor,5,usd,f1\n", {"title": "title", "description": "description", "transaction_reference": "transaction_reference", "counterparty": "counterparty", "amount": "amount", "currency": "currency", "external_transaction_id": "external_transaction_id"}, {"transaction_reference", "counterparty"}),
    ("employee_request", "title,description,request_kind,start_date,end_date,external_request_id\nLeave,Text,leave,2026-12-15,2026-12-16,e1\n", {"title": "title", "description": "description", "request_kind": "request_kind", "start_date": "start_date", "end_date": "end_date", "external_request_id": "external_request_id"}, {"request_kind", "start_date", "end_date"}),
    ("vendor_invoice", "title,description,vendor_id,invoice_number,invoice_date,amount,currency\nInvoice,Text,v1,i1,2026-12-01,5,usd\n", {"title": "title", "description": "description", "vendor_id": "vendor_id", "invoice_number": "invoice_number", "invoice_date": "invoice_date", "amount": "amount", "currency": "currency"}, {"vendor_id", "invoice_number", "invoice_date"}),
    ("operational_issue", "title,description,affected_service,severity,external_incident_id\nIncident,Text,api,high,o1\n", {"title": "title", "description": "description", "affected_service": "affected_service", "severity": "severity", "external_incident_id": "external_incident_id"}, {"affected_service", "severity"}),
]


@pytest.mark.parametrize("request_type,csv_text,mapping,detail_fields", CSV_CASES)
def test_csv_structured_mapping_validates_all_six_workflows(request_type, csv_text, mapping, detail_fields):
    headers_found, rows = extract_csv(csv_text.encode(), 10)
    valid, errors = transform_and_validate(headers_found, rows, mapping, request_type)
    assert not errors
    assert len(valid) == 1
    payload = valid[0]["payload"]
    assert payload["title"]
    if detail_fields:
        assert set(payload["category_details"]) == detail_fields
    else:
        assert "category_details" not in payload
    assert valid[0]["identity_key"]


@pytest.mark.parametrize("request_type,csv_text,mapping,_detail_fields", CSV_CASES)
def test_csv_invalid_category_rows_are_rejected_for_all_workflows(
    request_type, csv_text, mapping, _detail_fields,
):
    invalid_values = {
        "purchase_request": (",20,usd,", ",0,usd,"),
        "customer_complaint": (",c1,device,", ",c1,,"),
        "financial_transaction": (",5,usd,", ",-5,usd,"),
        "employee_request": (",leave,", ",unsupported,"),
        "vendor_invoice": ("2026-12-01", "2026-99-99"),
        "operational_issue": (",high,", ",urgent,"),
    }
    old, new = invalid_values[request_type]
    invalid_csv = csv_text.replace(old, new, 1).encode()
    headers_found, rows = extract_csv(invalid_csv, 10)
    valid, errors = transform_and_validate(headers_found, rows, mapping, request_type)
    assert valid == []
    assert errors
    assert errors[0]["row_number"] == 2


@pytest.mark.parametrize("request_type,csv_text,mapping,_detail_fields", CSV_CASES)
def test_csv_duplicate_identities_are_separate_from_rejected_rows(request_type, csv_text, mapping, _detail_fields):
    from backend.app.data_ingestion.csv_etl import count_duplicate_rows, count_rejected_rows

    header, row = csv_text.strip().split("\n")
    headers_found, rows = extract_csv(f"{header}\n{row}\n{row}\n".encode(), 10)
    valid, errors = transform_and_validate(headers_found, rows, mapping, request_type)
    assert len(valid) == 1
    assert count_duplicate_rows(errors) == 1
    assert count_rejected_rows(errors) == 0
    assert errors[0]["error_code"] == "DUPLICATE_RECORD"


@pytest.mark.parametrize("request_type,csv_text,mapping,_detail_fields", CSV_CASES)
def test_csv_import_tenant_scope_is_independent_for_all_workflows(request_type, csv_text, mapping, _detail_fields):
    from backend.app.data_ingestion.service import run_csv_import
    from backend.app.models import BusinessRequest, Tenant, User

    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    tenant_ids = [uuid4(), uuid4()]
    user_ids = [uuid4(), uuid4()]
    with SessionLocal() as db:
        for index in range(2):
            db.add(Tenant(id=tenant_ids[index], name=f"CSV Tenant {index}", slug=f"csv-tenant-{index}-{tenant_ids[index].hex[:8]}", status="active"))
            db.add(User(id=user_ids[index], tenant_id=tenant_ids[index], email=f"csv-{index}-{user_ids[index].hex[:8]}@example.test", password_hash="test-only", status="active"))
        db.commit()
        for index in range(2):
            job = run_csv_import(db, tenant_ids[index], user_ids[index], "synthetic.csv", csv_text.encode(), mapping, request_type, 10)
            assert job.status == "completed"
            assert job.inserted_rows == 1
        requests = db.scalars(select(BusinessRequest).where(BusinessRequest.request_type == request_type)).all()
        assert {item.tenant_id for item in requests} == set(tenant_ids)
        for tenant_id in tenant_ids:
            assert len([item for item in requests if item.tenant_id == tenant_id]) == 1
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def test_csv_dotted_category_mapping_validates_and_deduplicates_invoice_identity():
    content = (
        b"title,description,vendor,invoice,invoice_date,amount,currency\n"
        b"Invoice,Vendor bill,v-1,i-1,2026-12-01,100,usd\n"
        b"Invoice copy,Vendor bill,v-1,i-1,2026-12-01,100,usd\n"
    )
    mapping = {
        "title": "title", "description": "description",
        "vendor": "category_details.vendor_id",
        "invoice": "category_details.invoice_number",
        "invoice_date": "category_details.invoice_date",
        "amount": "amount", "currency": "currency",
    }
    headers_found, rows = extract_csv(content, 10)
    valid, errors = transform_and_validate(headers_found, rows, mapping, "vendor_invoice")
    assert len(valid) == 1
    assert valid[0]["payload"]["category_details"]["vendor_id"] == "v-1"
    assert valid[0]["identity_key"]
    assert errors[0]["error_code"] == "DUPLICATE_RECORD"


def test_csv_mapping_rejects_unknown_category_detail_target():
    headers_found, rows = extract_csv(b"title,description,unknown\nA,B,x\n", 10)
    with pytest.raises(ValueError, match="Unsupported category field mapping"):
        transform_and_validate(headers_found, rows, {
            "title": "title", "description": "description",
            "unknown": "category_details.approval_authority",
        }, "customer_complaint")


@pytest.mark.parametrize("request_type,csv_text,mapping,_detail_fields", CSV_CASES)
def test_csv_import_history_is_tenant_isolated_for_each_workflow(
    etl_db, request_type, csv_text, mapping, _detail_fields,
):
    client, _ = etl_db
    tenant_a = register(client, f"CSV isolation A {uuid4().hex}", f"csv-a-{uuid4().hex}@etl.example")
    tenant_b = register(client, f"CSV isolation B {uuid4().hex}", f"csv-b-{uuid4().hex}@etl.example")
    assert tenant_a.status_code == tenant_b.status_code == 201
    created = client.post(
        "/api/v1/imports",
        headers=headers(tenant_a),
        files={"file": ("synthetic.csv", io.BytesIO(csv_text.encode()), "text/csv")},
        data={"request_type": request_type, "mapping": json.dumps(mapping)},
    )
    assert created.status_code == 201, created.text
    assert created.json()["inserted_rows"] == 1
    import_id = created.json()["id"]
    assert client.get(
        f"/api/v1/imports/{import_id}", headers=headers(tenant_b),
    ).status_code == 404
    assert client.get(
        f"/api/v1/imports/{import_id}/errors", headers=headers(tenant_b),
    ).status_code == 404
