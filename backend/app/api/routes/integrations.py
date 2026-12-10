import re
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.db.session import get_db
from backend.app.identity.dependencies import get_current_tenant_id, require_roles
from backend.app.data_ingestion.csv_etl import count_rejected_rows
from backend.app.integrations.postgres_connector import (
    ConnectorConfigurationError,
    authorized_secret_environment_variable,
    resolve_password_with_prefix,
    test_postgres_connection,
    validate_integration_config,
)
from backend.app.models import Integration, User


router = APIRouter(prefix="/api/v1", tags=["Data Integrations"])


class IntegrationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    provider: str = "postgresql"
    secret_reference: str = Field(
        min_length=1,
        max_length=100,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$",
    )
    config: dict


class SourcePreview(BaseModel):
    request_type: str
    mapping: dict


SENSITIVE_CONFIG_KEY = re.compile(
    r"(?:password|secret|token|credential|connection.?string|"
    r"database.?url|^dsn$|^url$)",
    re.IGNORECASE,
)
ALLOWED_CONFIG_FIELDS = {"host", "port", "database", "username", "table"}


def approved_hosts():
    settings = get_settings()
    return {
        host.strip()
        for host in settings.approved_database_hosts.split(",")
        if host.strip()
    }


def private_database_hosts():
    settings = get_settings()
    return {
        host.strip()
        for host in settings.allow_private_database_hosts.split(",")
        if host.strip()
    }


def public_integration(integration):
    return {
        "id": integration.id,
        "tenant_id": integration.tenant_id,
        "name": integration.name,
        "provider": integration.provider,
        "status": integration.status,
        "secret_reference": integration.secret_reference,
    }


@router.post("/integrations", status_code=status.HTTP_201_CREATED)
def create_integration(
    body: IntegrationCreate,
    current_user: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    if body.provider != "postgresql":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Only the PostgreSQL connector is supported",
        )
    settings = get_settings()
    try:
        secret_environment_variable = authorized_secret_environment_variable(
            tenant_id,
            body.secret_reference,
            settings.source_secret_bindings,
            settings.source_secret_prefix,
        )
        resolve_password_with_prefix(
            secret_environment_variable,
            settings.source_secret_prefix,
        )
    except ConnectorConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error
    if any(SENSITIVE_CONFIG_KEY.search(str(key)) for key in body.config):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Raw credentials are not allowed in integration configuration",
        )
    if set(body.config) - ALLOWED_CONFIG_FIELDS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Integration configuration contains unsupported fields",
        )
    config = dict(body.config)
    config["secret_reference"] = body.secret_reference
    try:
        validate_integration_config(config, approved_hosts())
    except ConnectorConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error
    integration = Integration(
        tenant_id=tenant_id,
        name=body.name,
        provider="postgresql",
        status="disconnected",
        secret_reference=body.secret_reference,
        config=config,
    )
    db.add(integration)
    db.commit()
    db.refresh(integration)
    return public_integration(integration)


@router.get("/integrations")
def list_integrations(
    _: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    integrations = db.scalars(
        select(Integration)
        .where(Integration.tenant_id == tenant_id)
        .order_by(Integration.id)
    ).all()
    return [public_integration(item) for item in integrations]


@router.get("/integrations/{integration_id}")
def get_integration(
    integration_id: UUID,
    _: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    integration = db.scalar(
        select(Integration).where(
            Integration.tenant_id == tenant_id,
            Integration.id == integration_id,
        )
    )
    if integration is None:
        raise HTTPException(status_code=404, detail="Integration not found")
    return public_integration(integration)


@router.post("/integrations/{integration_id}/test")
def test_integration(
    integration_id: UUID,
    current_user: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    integration = db.scalar(
        select(Integration).where(
            Integration.tenant_id == tenant_id,
            Integration.id == integration_id,
        )
    )
    if integration is None:
        raise HTTPException(status_code=404, detail="Integration not found")
    settings = get_settings()
    try:
        secret_environment_variable = authorized_secret_environment_variable(
            tenant_id,
            integration.secret_reference,
            settings.source_secret_bindings,
            settings.source_secret_prefix,
        )
        result = test_postgres_connection(
            integration.config,
            approved_hosts(),
            secret_environment_variable=secret_environment_variable,
            source_secret_prefix=settings.source_secret_prefix,
            allow_private_hosts=private_database_hosts(),
            sslmode=settings.source_sslmode,
            sslrootcert=settings.source_sslrootcert,
        )
    except ConnectorConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error
    integration.status = "connected"
    db.commit()
    return result


@router.post("/integrations/{integration_id}/preview")
def preview_integration(
    integration_id: UUID,
    body: SourcePreview,
    current_user: User = Depends(require_roles("admin")),
    tenant_id: UUID = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    integration = db.scalar(
        select(Integration).where(
            Integration.tenant_id == tenant_id,
            Integration.id == integration_id,
        )
    )
    if integration is None:
        raise HTTPException(status_code=404, detail="Integration not found")
    table = integration.config.get("table")
    if not table:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A controlled table must be configured",
        )
    try:
        settings = get_settings()
        secret_environment_variable = authorized_secret_environment_variable(
            tenant_id,
            integration.secret_reference,
            settings.source_secret_bindings,
            settings.source_secret_prefix,
        )
        from backend.app.integrations.postgres_connector import extract_postgres_table
        from backend.app.data_ingestion.csv_etl import (
            canonical_request_type,
            transform_and_validate,
        )
        request_type = canonical_request_type(body.request_type)
        headers, rows = extract_postgres_table(
            integration.config,
            approved_hosts(),
            secret_environment_variable=secret_environment_variable,
            source_secret_prefix=settings.source_secret_prefix,
            max_rows=20,
            allow_private_hosts=private_database_hosts(),
            sslmode=settings.source_sslmode,
            sslrootcert=settings.source_sslrootcert,
            columns=tuple(body.mapping),
        )
        valid, errors = transform_and_validate(
            headers,
            rows,
            body.mapping,
            request_type,
        )
    except ConnectorConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error
    return {
        "integration_id": integration.id,
        "table": table,
        "total_rows": len(rows),
        "valid_rows": len(valid),
        "rejected_rows": count_rejected_rows(errors),
        "preview": [item["payload"] for item in valid[:20]],
        "errors": errors[:100],
    }
