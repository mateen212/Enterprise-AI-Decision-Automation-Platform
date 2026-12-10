# Module 3 Final Code Review Export

**Review scope:** read-only source and Git inspection of commit
`5b6c7a849fae774f5b1679a02d3b1d8565292478`. No application code, database, or commit was
changed by this review. The only intended worktree addition is this report.

## 1. Git state and commit details

### Requested Git commands and observed output

`git status --short` returned no output: the worktree was clean before this report was created.

`git branch --show-current`:

```text
main
```

`git log -5 --oneline --decorate`:

```text
5b6c7a8 (HEAD -> main) feat: Implement Module 3 ETL pipeline with PostgreSQL integration
631a384 Enhance request management with status transitions, JWT secret generation, and audit logging
99cfef1 Implement multi-tenant identity and authorization features with registration, login, and user management
0012a52 Add initial project structure, documentation, and Docker setup
```

`git show --stat --oneline HEAD`:

```text
5b6c7a8 feat: Implement Module 3 ETL pipeline with PostgreSQL integration
 backend/app/api/routes/imports.py                  | 330 +++++++++
 backend/app/api/routes/integrations.py             | 223 ++++++
 backend/app/core/config.py                         |  28 +
 backend/app/data_ingestion/csv_etl.py              | 225 ++++++
 backend/app/data_ingestion/lifecycle.py            |  20 +
 backend/app/data_ingestion/service.py              | 353 ++++++++++
 backend/app/integrations/postgres_connector.py     | 214 ++++++
 backend/app/main.py                                |   6 +-
 backend/app/models/__init__.py                     |   6 +
 backend/app/models/entities.py                     | 232 +++++++
 backend/app/tests/test_data_ingestion_and_integrations.py              | 764 +++++++++++++++++++++
 .../7f4c2a9d1e20_existing_module_2_revision.py     |  22 +
 .../versions/a31f7c4d9e62_module_3_etl.py          | 128 ++++
 .../b8d42e1c4f90_module_3_import_fingerprint.py    |  44 ++
 backend/requirements.txt                           |   3 +-
 data/sample/purchase_requests.csv                  |   3 +
 docker-compose.yml                                |   2 +
 docs/SECURITY_AND_TENANCY.md                       |   9 +-
 docs/modules/DATA_INTEGRATION_AND_ETL.md      | 110 +++
 19 files changed, 2719 insertions(+), 3 deletions(-)
```

`git diff HEAD~1 HEAD --check` returned no output and exited successfully.

`git show --format=fuller --no-patch HEAD`:

```text
commit 5b6c7a849fae774f5b1679a02d3b1d8565292478
Author:     mateen212 <mateenzahid1598@gmail.com>
AuthorDate: Thu Dec 10 01:58:52 2026 +0500
Commit:     mateen212 <mateenzahid1598@gmail.com>
CommitDate: Thu Dec 10 01:58:52 2026 +0500

    feat: Implement Module 3 ETL pipeline with PostgreSQL integration

    - Add tests for CSV extraction, transformation, and import processes.
    - Create migration scripts for Module 3, including import jobs and error handling.
    - Introduce tenant-scoped import fingerprint uniqueness in business requests.
    - Update requirements to include python-multipart for file uploads.
    - Add sample CSV data for purchase requests.
    - Enhance docker-compose configuration for database host approvals.
    - Expand documentation on data integration, ETL processes, and security measures.
```

`git show --stat HEAD`:

```text
commit 5b6c7a849fae774f5b1679a02d3b1d8565292478
Author:     mateen212 <mateenzahid1598@gmail.com>
Date:       Thu Dec 10 01:58:52 2026 +0500

    feat: Implement Module 3 ETL pipeline with PostgreSQL integration

    - Add tests for CSV extraction, transformation, and import processes.
    - Create migration scripts for Module 3, including import jobs and error handling.
    - Introduce tenant-scoped import fingerprint uniqueness in business requests.
    - Update requirements to include python-multipart for file uploads.
    - Add sample CSV data for purchase requests.
    - Enhance docker-compose configuration for database host approvals.
    - Expand documentation on data integration, ETL processes, and security measures.

 backend/app/api/routes/imports.py                  | 330 +++++++++
 backend/app/api/routes/integrations.py             | 223 ++++++
 backend/app/core/config.py                         |  28 +
 backend/app/data_ingestion/csv_etl.py              | 225 ++++++
 backend/app/data_ingestion/lifecycle.py            |  20 +
 backend/app/data_ingestion/service.py              | 353 ++++++++++
 backend/app/integrations/postgres_connector.py     | 214 ++++++
 backend/app/main.py                                |   6 +-
 backend/app/models/__init__.py                     |   6 +
 backend/app/models/entities.py                     | 232 +++++++
 backend/app/tests/test_data_ingestion_and_integrations.py              | 764 +++++++++++++++++++++
 .../7f4c2a9d1e20_existing_module_2_revision.py     |  22 +
 .../versions/a31f7c4d9e62_module_3_etl.py          | 128 ++++
 .../b8d42e1c4f90_module_3_import_fingerprint.py    |  44 ++
 backend/requirements.txt                           |   3 +-
 data/sample/purchase_requests.csv                  |   3 +
 docker-compose.yml                                |   2 +
 docs/SECURITY_AND_TENANCY.md                       |   9 +-
 docs/modules/DATA_INTEGRATION_AND_ETL.md      | 110 +++
 19 files changed, 2719 insertions(+), 3 deletions(-)
```

The requested `git status --short` commands returned no output before report creation, meaning
there were no pre-existing modifications, deletions, or untracked files. After report creation,
the final status is:

```text
?? docs/reviews/
```

The directory contains only this requested report.

### Commit identity

The checked-out full commit hash matches the supplied hash:
`5b6c7a849fae774f5b1679a02d3b1d8565292478`.

## 2. Migration review

### Revisions and schema changes

| Revision | Parent | Changes |
|---|---|---|
| `7f4c2a9d1e20` | `0c386b75639d` | No-op bridge; creates no schema objects. |
| `a31f7c4d9e62` | `7f4c2a9d1e20` | Adds `integrations.name` and `integrations.config`; creates `import_jobs`, `import_errors`, and their tenant/status/time indexes and composite tenant foreign keys. |
| `b8d42e1c4f90` | `a31f7c4d9e62` | Adds nullable `business_requests.import_fingerprint`, copies qualifying 64-character lowercase hex values from JSON payloads, and adds a unique `(tenant_id, import_fingerprint)` index. |

The fingerprint unique index is tenant-scoped. The migration backfill filters values to lowercase
hex with length 64. Null fingerprints remain multiply insertable under PostgreSQL unique-index
semantics.

Downgrade of `b8d42e1c4f90` drops the new index and column. It does not delete request rows, but
does discard the structured fingerprint column (the historical JSON payload may still contain
the old copy). Downgrade of `a31f7c4d9e62` drops both import tables and the integration
configuration/name columns; that destroys import history, error reports, and integration
configuration stored there. The code defines no archival or export step.

### Historical bridge assessment

The source comment says the `7f4c2a9d1e20` revision was already applied to the existing database,
but the historical migration file is absent from this repository. The no-op bridge permits
Alembic to construct a graph and advance a database already stamped at that revision; it does not
reconstruct or validate the missing Module 2 schema. The repository alone cannot prove that the
live database matches the missing revision. On a fresh database, the bridge performs no Module 2
operations between the initial migration and Module 3. Therefore fresh-install equivalence is
not established and the bridge must not be interpreted as a complete Module 2 migration.

No live database was queried or changed during this read-only export. Prior conversation output
showed `alembic check` succeeding on the then-running database; that does not prove a fresh
database can be reconstructed from committed migrations.

### Complete source: `7f4c2a9d1e20_existing_module_2_revision.py`

```python
"""Existing Module 2 revision bridge

Revision ID: 7f4c2a9d1e20
Revises: 0c386b75639d

This repository snapshot predates the migration file for an already-applied
database revision. It is a no-op bridge so existing databases can advance to
Module 3 without resetting or modifying existing data.
"""

revision = "7f4c2a9d1e20"
down_revision = "0c386b75639d"
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
```

### Complete source: `a31f7c4d9e62_module_3_etl.py`

```python
"""module 3 data integration and etl

Revision ID: a31f7c4d9e62
Revises: 7f4c2a9d1e20
Create Date: 2026-12-10
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "a31f7c4d9e62"
down_revision = "7f4c2a9d1e20"
branch_labels = None
depends_on = None


json_variant = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade():
    op.add_column(
        "integrations",
        sa.Column("name", sa.String(length=200), nullable=False, server_default="Integration"),
    )
    op.add_column(
        "integrations",
        sa.Column("config", json_variant, nullable=False, server_default=sa.text("'{}'")),
    )
    op.alter_column("integrations", "name", server_default=None)
    op.alter_column("integrations", "config", server_default=None)

    op.create_table(
        "import_jobs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("integration_id", sa.UUID(), nullable=True),
        sa.Column("source_type", sa.String(length=30), nullable=False),
        sa.Column("source_name", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("mapping", json_variant, nullable=False),
        sa.Column("request_type", sa.String(length=50), nullable=False),
        sa.Column("source_metadata", json_variant, nullable=False),
        sa.Column("total_rows", sa.Integer(), nullable=False),
        sa.Column("valid_rows", sa.Integer(), nullable=False),
        sa.Column("inserted_rows", sa.Integer(), nullable=False),
        sa.Column("skipped_rows", sa.Integer(), nullable=False),
        sa.Column("rejected_rows", sa.Integer(), nullable=False),
        sa.Column("error_summary", json_variant, nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_import_jobs_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "created_by"],
            ["users.tenant_id", "users.id"],
            name=op.f("fk_import_jobs_tenant_id_users"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "integration_id"],
            ["integrations.tenant_id", "integrations.id"],
            name=op.f("fk_import_jobs_tenant_id_integrations"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_jobs")),
        sa.UniqueConstraint("tenant_id", "id", name="uq_import_jobs_tenant_id"),
    )
    op.create_index(
        "ix_import_jobs_tenant_status",
        "import_jobs",
        ["tenant_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_import_jobs_tenant_created",
        "import_jobs",
        ["tenant_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "import_errors",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("import_id", sa.UUID(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("field_name", sa.String(length=200), nullable=True),
        sa.Column("error_code", sa.String(length=100), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("source_value", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_import_errors_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "import_id"],
            ["import_jobs.tenant_id", "import_jobs.id"],
            name=op.f("fk_import_errors_tenant_id_import_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_errors")),
    )
    op.create_index(
        "ix_import_errors_tenant_import",
        "import_errors",
        ["tenant_id", "import_id"],
        unique=False,
    )


def downgrade():
    op.drop_index("ix_import_errors_tenant_import", table_name="import_errors")
    op.drop_table("import_errors")
    op.drop_index("ix_import_jobs_tenant_created", table_name="import_jobs")
    op.drop_index("ix_import_jobs_tenant_status", table_name="import_jobs")
    op.drop_table("import_jobs")
    op.drop_column("integrations", "config")
    op.drop_column("integrations", "name")
```

### Complete source: `b8d42e1c4f90_module_3_import_fingerprint.py`

```python
"""add tenant-scoped import fingerprint uniqueness

Revision ID: b8d42e1c4f90
Revises: a31f7c4d9e62
Create Date: 2026-12-10
"""

from alembic import op
import sqlalchemy as sa


revision = "b8d42e1c4f90"
down_revision = "a31f7c4d9e62"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "business_requests",
        sa.Column("import_fingerprint", sa.String(length=64), nullable=True),
    )
    op.execute(
        """
        UPDATE business_requests
        SET import_fingerprint = payload->>'_import_fingerprint'
        WHERE payload ? '_import_fingerprint'
          AND payload->>'_import_fingerprint' ~ '^[0-9a-f]{64}$'
        """
    )
    op.create_index(
        "uq_business_requests_tenant_import_fingerprint",
        "business_requests",
        ["tenant_id", "import_fingerprint"],
        unique=True,
    )


def downgrade():
    op.drop_index(
        "uq_business_requests_tenant_import_fingerprint",
        table_name="business_requests",
    )
    op.drop_column("business_requests", "import_fingerprint")
```

## 3. PostgreSQL connector security review

### Findings

- Hostnames must match `APPROVED_DATABASE_HOSTS` exactly; syntactically they must match
  `^[A-Za-z0-9.-]+$`. Ports are separately parsed and range-checked.
- `socket.getaddrinfo` is called and every returned address is examined. Loopback and private
  ranges are blocked unless the exact hostname appears in `ALLOW_PRIVATE_DATABASE_HOSTS`.
  Link-local, reserved, and multicast addresses are rejected even with private-host permission.
  Link-local rejection covers the conventional `169.254.0.0/16` metadata route. The implementation
  does not explicitly identify every provider-specific metadata address/range.
- `localhost` and `db` are both explicitly approved and private-trusted by the Compose defaults.
  This makes them valid trusted deployment destinations; `localhost` resolves to loopback.
- DNS is resolved for validation, then Psycopg connects using the original hostname, causing a
  second resolution. The checked address is not pinned to the socket, so DNS rebinding between
  validation and connect remains possible.
- `connect_timeout` defaults to five seconds. It bounds PostgreSQL connection establishment;
  DNS resolution has no explicit timeout, and the checked-in timeout test never reaches the
  connection attempt.
- Extraction supplies `default_transaction_read_only=on` and issues `SET TRANSACTION READ ONLY`
  before its query. It does not verify that source credentials belong to a read-only database
  role. The integration test uses the platform's configured PostgreSQL user as the source user,
  rather than a separate least-privilege read-only role.
- Extraction validates then composes table identifiers as `psycopg.sql.Identifier` components and
  parameterizes `LIMIT`. The connection-test path uses a validated identifier string concatenated
  into a `SELECT ... LIMIT 0` statement rather than `Identifier`; the current restricted regex
  prevents punctuation-based SQL injection there but quoting should still be made consistent.
- Secret references are regex-checked as environment variable names and must begin with the
  configured prefix. They resolve from `os.environ`. A tenant cannot choose an arbitrary variable
  under the default prefix unless that variable exists, but can select any matching variable
  present in that namespace. Prefix configuration has no non-empty/strict validation; setting it
  to an empty string disables the namespace boundary. The prefix is not an explicit per-secret
  allowlist.
- Direct connector errors use generic messages and do not print the password. Integration GET
  responses return only the secret reference, not connection config. However, import services
  persist `str(error)` in `error_summary`; generic connector errors are safe, but arbitrary
  database-layer exception strings are not centrally scrubbed. The code has no explicit logging
  of secret values.

### Complete source: `backend/app/integrations/postgres_connector.py`

```python
import os
import re
import socket
import ipaddress
from urllib.parse import quote_plus

import psycopg
from psycopg import sql


HOST_PATTERN = re.compile(r"^[A-Za-z0-9.-]+$")
TABLE_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")


class ConnectorConfigurationError(ValueError):
    pass


def _validate_config(config, approved_hosts):
    host = str(config.get("host", "")).strip()
    database = str(config.get("database", "")).strip()
    username = str(config.get("username", "")).strip()
    secret_reference = str(config.get("secret_reference", "")).strip()
    table = str(config.get("table", "")).strip()

    if not HOST_PATTERN.fullmatch(host):
        raise ConnectorConfigurationError("Invalid database host")
    if host not in approved_hosts:
        raise ConnectorConfigurationError("Database host is not approved")
    if not database or not username:
        raise ConnectorConfigurationError("Database and username are required")
    if not secret_reference:
        raise ConnectorConfigurationError("A secret reference is required")
    if table and not TABLE_PATTERN.fullmatch(table):
        raise ConnectorConfigurationError("Invalid table name")
    return host, database, username, secret_reference, table


def resolve_password(secret_reference):
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", secret_reference):
        raise ConnectorConfigurationError("Invalid environment secret reference")
    password = os.environ.get(secret_reference)
    if not password:
        raise ConnectorConfigurationError(
            "The configured environment secret is unavailable"
        )
    return password


def resolve_password_with_prefix(secret_reference, prefix):
    if not secret_reference.startswith(prefix):
        raise ConnectorConfigurationError(
            "Secret references must use the configured ETL secret prefix"
        )
    return resolve_password(secret_reference)


def validate_resolved_host_addresses(host, allow_private=False):
    try:
        records = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as error:
        raise ConnectorConfigurationError(
            "Database host could not be resolved"
        ) from error

    addresses = {
        str(record[4][0])
        for record in records
        if record[4]
    }
    if not addresses:
        raise ConnectorConfigurationError("Database host resolved to no addresses")

    for address in addresses:
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError as error:
            raise ConnectorConfigurationError(
                "Database host resolved to an invalid address"
            ) from error
        if parsed.is_link_local or parsed.is_reserved or parsed.is_multicast:
            raise ConnectorConfigurationError(
                "Database host resolved to a restricted network address"
            )
        if not allow_private and (
            parsed.is_loopback or parsed.is_private
        ):
            raise ConnectorConfigurationError(
                "Database host resolved to a restricted network address"
            )
    return sorted(addresses)


def test_postgres_connection(
    config,
    approved_hosts,
    timeout_seconds=5,
    allow_private_hosts=None,
):
    host, database, username, secret_reference, table = _validate_config(
        config,
        approved_hosts,
    )
    private_hosts = set(allow_private_hosts or [])
    validate_resolved_host_addresses(
        host,
        allow_private=host in private_hosts,
    )
    prefix = os.environ.get("ETL_SOURCE_SECRET_PREFIX", "ETL_SOURCE_SECRET_")
    password = resolve_password_with_prefix(secret_reference, prefix)
    try:
        port = int(config.get("port", 5432))
    except (TypeError, ValueError) as error:
        raise ConnectorConfigurationError("Invalid database port") from error
    if port < 1 or port > 65535:
        raise ConnectorConfigurationError("Invalid database port")

    connection_string = (
        f"postgresql://{quote_plus(username)}:{quote_plus(password)}"
        f"@{host}:{port}/{quote_plus(database)}"
    )
    try:
        with psycopg.connect(
            connection_string,
            connect_timeout=timeout_seconds,
            application_name="enterprise-ai-platform-etl",
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SET default_transaction_read_only = on")
                cursor.execute("SELECT 1")
                cursor.fetchone()
                if table:
                    cursor.execute(
                        "SELECT 1 FROM "
                        + table
                        + " LIMIT 0"
                    )
    except psycopg.Error as error:
        raise ConnectorConfigurationError(
            "PostgreSQL connection test failed"
        ) from error
    return {
        "connected": True,
        "read_only": True,
        "table": table or None,
    }


def extract_postgres_table(
    config,
    approved_hosts,
    max_rows=1000,
    timeout_seconds=5,
    allow_private_hosts=None,
):
    host, database, username, secret_reference, table = _validate_config(
        config,
        approved_hosts,
    )
    if not table:
        raise ConnectorConfigurationError("A controlled table is required")

    private_hosts = set(allow_private_hosts or [])
    validate_resolved_host_addresses(
        host,
        allow_private=host in private_hosts,
    )

    prefix = os.environ.get("ETL_SOURCE_SECRET_PREFIX", "ETL_SOURCE_SECRET_")
    password = resolve_password_with_prefix(secret_reference, prefix)
    try:
        port = int(config.get("port", 5432))
    except (TypeError, ValueError) as error:
        raise ConnectorConfigurationError("Invalid database port") from error
    if port < 1 or port > 65535:
        raise ConnectorConfigurationError("Invalid database port")

    connection_string = (
        f"postgresql://{quote_plus(username)}:{quote_plus(password)}"
        f"@{host}:{port}/{quote_plus(database)}"
    )
    try:
        with psycopg.connect(
            connection_string,
            connect_timeout=timeout_seconds,
            application_name="enterprise-ai-platform-etl",
            options="-c default_transaction_read_only=on",
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
                parts = table.split(".")
                identifier = sql.SQL(".").join(
                    sql.Identifier(part) for part in parts
                )
                cursor.execute(
                    sql.SQL("SELECT * FROM {} LIMIT %s").format(identifier),
                    (max_rows,),
                )
                names = [description.name for description in cursor.description]
                rows = cursor.fetchall()
    except psycopg.Error as error:
        raise ConnectorConfigurationError(
            "PostgreSQL source extraction failed"
        ) from error

    extracted = []
    for row_number, values in enumerate(rows, start=2):
        extracted.append({
            "row_number": row_number,
            "values": {
                str(name): value for name, value in zip(names, values)
            },
        })
    return names, extracted
```

### Complete source: `backend/app/core/config.py`

```python
import math
from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        populate_by_name=True,
    )

    app_name: str = "Enterprise AI Decision & Automation Platform"
    app_version: str = "0.3.0"
    environment: str = "development"

    database_url: str = Field(alias="DATABASE_URL")

    sql_echo: bool = False

    allow_tenant_registration: bool = Field(
        default=False,
        alias="ALLOW_TENANT_REGISTRATION",
    )

    jwt_secret_key: str = Field(
        alias="JWT_SECRET_KEY",
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-fA-F]{64}$",
    )

    jwt_access_token_expire_minutes: int = Field(
        default=30,
        alias="JWT_ACCESS_TOKEN_EXPIRE_MINUTES",
        ge=5,
        le=1440,
    )

    csv_upload_limit_bytes: int = Field(
        default=10 * 1024 * 1024,
        alias="CSV_UPLOAD_LIMIT_BYTES",
        ge=1024,
    )

    csv_row_limit: int = Field(
        default=10_000,
        alias="CSV_ROW_LIMIT",
        ge=1,
        le=1_000_000,
    )

    approved_database_hosts: str = Field(
        default="localhost,db",
        alias="APPROVED_DATABASE_HOSTS",
    )

    source_secret_prefix: str = Field(
        default="ETL_SOURCE_SECRET_",
        alias="ETL_SOURCE_SECRET_PREFIX",
    )

    allow_private_database_hosts: str = Field(
        default="",
        alias="ALLOW_PRIVATE_DATABASE_HOSTS",
    )

    @model_validator(mode="after")
    def validate_security_settings(self):
        secret_bytes = bytes.fromhex(self.jwt_secret_key)

        if len(set(secret_bytes)) < 16:
            raise ValueError(
                "JWT_SECRET_KEY must contain at least 16 distinct bytes."
            )

        frequencies = {
            value: secret_bytes.count(value)
            for value in set(secret_bytes)
        }
        entropy = -sum(
            (count / len(secret_bytes)) * math.log2(count / len(secret_bytes))
            for count in frequencies.values()
        )

        if entropy < 4.0:
            raise ValueError(
                "JWT_SECRET_KEY has insufficient byte entropy."
            )

        for period in range(1, len(secret_bytes) // 2 + 1):
            if len(secret_bytes) % period == 0 and secret_bytes == (
                secret_bytes[:period] * (len(secret_bytes) // period)
            ):
                raise ValueError(
                    "JWT_SECRET_KEY must not contain a repeated pattern."
                )

        if all(
            value == (secret_bytes[0] + index) % 256
            for index, value in enumerate(secret_bytes)
        ) or all(
            value == (secret_bytes[0] - index) % 256
            for index, value in enumerate(secret_bytes)
        ):
            raise ValueError(
                "JWT_SECRET_KEY must not contain a sequential pattern."
            )

        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
```

### Complete source: `docker-compose.yml`

```yaml
services:
  api:
    build:
      context: .
      dockerfile: backend/Dockerfile

    container_name: enterprise-ai-api

    environment:
      DATABASE_URL: postgresql+psycopg://platform:${POSTGRES_PASSWORD}@db:5432/enterprise_ai
      JWT_SECRET_KEY: ${JWT_SECRET_KEY}
      JWT_ACCESS_TOKEN_EXPIRE_MINUTES: ${JWT_ACCESS_TOKEN_EXPIRE_MINUTES:-30}
      ALLOW_TENANT_REGISTRATION: ${ALLOW_TENANT_REGISTRATION:-false}
      APPROVED_DATABASE_HOSTS: ${APPROVED_DATABASE_HOSTS:-localhost,db}
      ALLOW_PRIVATE_DATABASE_HOSTS: ${ALLOW_PRIVATE_DATABASE_HOSTS:-localhost,db}

    volumes:
      - ./backend:/app/backend
      - ./alembic.ini:/app/alembic.ini

    ports:
      - "8000:8000"

    depends_on:
      db:
        condition: service_healthy
    restart: unless-stopped

  db:
    image: pgvector/pgvector:pg17
    container_name: enterprise-ai-db
    environment:
      POSTGRES_DB: enterprise_ai
      POSTGRES_USER: platform
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
    ports:
      - "127.0.0.1:5432:5432"
    volumes:
      - postgres_data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U platform -d enterprise_ai"]
      interval: 5s
      timeout: 5s
      retries: 5
    restart: unless-stopped

volumes:
  postgres_data:
```

The Compose file contains environment-variable references only; no resolved password or token
was read or copied into this report.

## 4. Fingerprint and concurrency review

### Identity model

`transform_and_validate` creates a JSON serialization from:

1. the request category string passed to the function, and
2. the transformed payload.

It uses sorted object keys, compact separators, ASCII escaping, UTF-8 bytes, and SHA-256. The
request category is included. The tenant ID is not in the digest; tenant isolation is provided by
the database unique index's separate `tenant_id` column.

Transformations trim strings, normalize date fields to ISO dates, decimal values to `Decimal`
string representations, currency to uppercase, and selected emails to lowercase validated
addresses. For all other fields the transformation is only trim-to-string. Mapping keys and
values are not comprehensively normalized or schema-validated. Determinism is therefore based on
the resulting payload values and JSON serialization, not on a documented category-specific
business identity.

Two legitimate separate records can be treated as duplicates if they have the same category and
normalized payload. This is especially plausible for repeated financial transactions or repeated
operational requests when the external transaction/issue identifier is absent from the mapping.
Conversely, records with distinct ancillary values can avoid de-duplication despite sharing a
real-world natural key. The implementation uses full-payload equality as an identity heuristic;
it does not define distinct natural keys for the six categories.

The DB unique index is the final integrity mechanism for rows that set `import_fingerprint`.
Both loaders still perform an application `SELECT` before insert, but a transaction race should
be arbitrated by the unique index. `db.begin_nested()` creates per-row savepoints, and
`IntegrityError` increments `skipped`; this preserves prior successful row inserts in the outer
transaction. The broad `IntegrityError` catch treats every integrity violation as a duplicate,
however, not only the fingerprint constraint; other per-row integrity failures can be
misreported as skipped. Counts also describe rows attempted before outer `commit`; a later outer
transaction failure rolls back loaded rows, while the error-reporting handler may save a failed
job separately.

The test named `test_real_postgres_tenant_scoped_import_uniqueness_and_rollback` uses two
connections but inserts and commits the first before inserting the second. It proves sequential
unique-index enforcement, not a simultaneous race. Source inspection supports the index as a
concurrency control, but no actual competing transactions are tested.

### Fingerprint calculation

Source: `backend/app/data_ingestion/csv_etl.py:148-205`.

```python
        if row_errors:
            errors.extend(row_errors)
        else:
            canonical = json.dumps(
                {"request_type": request_type, "payload": payload},
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
            )
            fingerprint = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            valid.append({
                "row_number": row_number,
                "payload": payload,
                "fingerprint": fingerprint,
            })

    fingerprints = set()
    deduplicated = []
    for item in valid:
        if item["fingerprint"] in fingerprints:
            errors.append({
                "row_number": item["row_number"],
                "field_name": None,
                "error_code": "DUPLICATE_RECORD",
                "explanation": "Duplicate record within this import",
                "source_value": None,
            })
        else:
            fingerprints.add(item["fingerprint"])
            deduplicated.append(item)

    return deduplicated, errors
```

### CSV loading path

Source: `backend/app/data_ingestion/service.py:109-151`. The tenant/category-scoped query is
application-level duplicate detection. The unique DB index and nested transaction provide the
race-safe conflict path.

```python
        inserted = 0
        skipped = 0
        for item in valid:
            payload_fingerprint = item["fingerprint"]
            existing = db.scalars(
                select(BusinessRequest).where(
                    BusinessRequest.tenant_id == tenant_id,
                    BusinessRequest.request_type == request_type,
                )
            ).all()
            duplicate = any(
                record.payload.get("_import_fingerprint") == payload_fingerprint
                for record in existing
            )
            if duplicate:
                skipped += 1
                continue

            payload = dict(item["payload"])
            payload["_import_fingerprint"] = payload_fingerprint
            payload["_source"] = {
                "import_id": str(job.id),
                "row_number": item["row_number"],
                "filename": filename,
            }
            try:
                with db.begin_nested():
                    db.add(BusinessRequest(
                        tenant_id=tenant_id,
                        submitted_by=user_id,
                        request_type=request_type,
                        status="submitted",
                        payload=payload,
                        import_fingerprint=payload_fingerprint,
                    ))
                    db.flush()
                inserted += 1
            except IntegrityError:
                skipped += 1
```

### PostgreSQL-source loading path

Source: `backend/app/data_ingestion/service.py:261-302`.

```python
        for item in valid:
            fingerprint = item["fingerprint"]
            existing = db.scalars(
                select(BusinessRequest).where(
                    BusinessRequest.tenant_id == tenant_id,
                    BusinessRequest.request_type == request_type,
                )
            ).all()
            if any(
                record.payload.get("_import_fingerprint") == fingerprint
                for record in existing
            ):
                skipped += 1
                continue

            payload = dict(item["payload"])
            payload["_import_fingerprint"] = fingerprint
            payload["_source"] = {
                "import_id": str(job.id),
                "row_number": item["row_number"],
                "integration_id": str(integration.id),
                "table": integration.config.get("table"),
            }
            try:
                with db.begin_nested():
                    db.add(BusinessRequest(
                        tenant_id=tenant_id,
                        submitted_by=user_id,
                        request_type=request_type,
                        status="submitted",
                        payload=payload,
                        import_fingerprint=fingerprint,
                    ))
                    db.flush()
                inserted += 1
            except IntegrityError:
                skipped += 1
```

### ORM uniqueness declaration

Source: `backend/app/models/entities.py:209-290`.

```python
        Index(
            "uq_business_requests_tenant_import_fingerprint",
            "tenant_id",
            "import_fingerprint",
            unique=True,
        ),
    )
...
    import_fingerprint: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
```

The DB constraint is tenant-scoped, but the fingerprint is not a robust category-specific
business key. High-impact requests with identical payloads can be incorrectly skipped. This is an
unresolved product/data correctness risk.

## 5. PostgreSQL test evidence and complete relevant tests

The test module contains SQLite fixture-based API/unit tests and several tests which directly
connect to `DATABASE_URL` with Psycopg/SQLAlchemy. The latter are genuinely PostgreSQL tests only
when `DATABASE_URL` is present and points at the Docker PostgreSQL service; otherwise they call
`pytest.skip`. This read-only export did not execute tests or connect to a database. In the
preceding implementation session, actual outputs recorded were:

- `docker compose exec api python -m pytest -q backend/app/tests/test_data_ingestion_and_integrations.py`: 14 passed.
- `docker compose exec api python -m pytest -q backend/app/tests/test_data_ingestion_and_integrations.py -k 'real_postgres or tenant_scoped_import_uniqueness or postgres_connection_timeout'`: 6 passed, 8 deselected.
- `docker compose exec api python -m pytest -q`: 37 passed.

Those prior outputs establish execution, not correctness of test names or coverage. The detailed
code review below finds gaps despite those passing counts.

| Test | Database path | Verified from source | Cleanup assessment |
|---|---|---|---|
| `test_real_postgres_extraction_and_loading` | Direct Psycopg setup plus SQLAlchemy session to `DATABASE_URL`; not SQLite. | Reads source table, loads a request, reruns and checks one skip. | **Unsafe:** unconditionally `DROP TABLE IF EXISTS "module3_etl_source"` before and after; can destroy a pre-existing table/data. Cleanup is not in `finally`. Uses application DB user as source identity, not a read-only role. |
| `test_real_postgres_tenant_isolation_and_cross_tenant_access` | FastAPI overridden to a SQLAlchemy session on PostgreSQL; direct Psycopg insert. | Two registered tenants; scoped list/detail/errors/retry/cancel/integration requests. | Exact UUID cleanup on success, but not protected by `finally`; app dependency overrides and engine cleanup are also skipped if assertions fail. Does not test tenant-A source import writes/doesn't write to B or client tenant override. |
| `test_real_postgres_tenant_scoped_import_uniqueness_and_rollback` | Direct Psycopg connections to PostgreSQL. | Same-tenant duplicate insert is rejected by actual unique index. | Exact tenant cleanup in `finally`. The two inserts are sequential; this does not create a concurrent race. |
| `test_real_postgres_partial_load_invalid_duplicate_and_retry` | SQLAlchemy session to PostgreSQL. | Valid plus invalid row counts, status, retry duplicate skip, one persisted request. | Deletes exact temporary tenant on success only; no `finally`. “Duplicate” here is a repeat across imports, not two same-file rows. |
| `test_postgres_connection_timeout_and_loopback_restriction` | No database connection; directly calls connector. | Loopback is rejected when explicit private-host allowlist is supplied. | No database resources. Does **not** test timeout: address validation rejects `127.0.0.1` before credential lookup/connect. |
| `test_real_postgres_loading_failure_rolls_back` | Trigger/function and loader use actual PostgreSQL. | Trigger raises during insert; status is `failed`; no tenant request is found. | Trigger/function and exact tenant cleanup are in `finally`. Test does not assert counters/error summary or audit-row transaction consistency. |

### Complete source: `test_real_postgres_extraction_and_loading`

`backend/app/tests/test_data_ingestion_and_integrations.py:282-412`

```python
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
```

### Complete source: `test_real_postgres_tenant_isolation_and_cross_tenant_access`

`backend/app/tests/test_data_ingestion_and_integrations.py:413-520`

```python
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
```

### Complete source: `test_real_postgres_tenant_scoped_import_uniqueness_and_rollback`

`backend/app/tests/test_data_ingestion_and_integrations.py:521-584`

```python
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
```

### Complete source: `test_real_postgres_partial_load_invalid_duplicate_and_retry`

`backend/app/tests/test_data_ingestion_and_integrations.py:585-660`

```python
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
```

### Complete source: `test_postgres_connection_timeout_and_loopback_restriction`

`backend/app/tests/test_data_ingestion_and_integrations.py:661-679`

```python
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
```

This test explicitly trusts the loopback host, then raises because the resolved address is
loopback/private. It does not set `ETL_SOURCE_SECRET_TEST`, does not call Psycopg, and does not
measure connection timeout.

### Complete source: `test_real_postgres_loading_failure_rolls_back`

`backend/app/tests/test_data_ingestion_and_integrations.py:680-end`

```python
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
```

### Test inventory notes

- `etl_db` is a SQLite `StaticPool` fixture and is appropriate only for unit/API tests. It is not a
  substitute for the direct PostgreSQL tests above.
- Real database tests skip when `DATABASE_URL` is absent.
- The “concurrent uniqueness” test is sequential.
- The “timeout” test validates loopback rejection, not timeout behavior.
- The extraction test uses a fixed table name and drops it both before and after the test. This is
  unsafe against a non-disposable/shared database and is a blocker for running the suite against a
  database that could contain a real table of that name.
- Several temporary-tenant tests perform cleanup only after assertions rather than in `finally`.
  The rollback test is the exception and uses `finally`.
- The two-tenant route test does not test a client-supplied tenant ID, nor does it test source
  import loading against tenant B while authenticated as tenant A.

## 6. Documentation review

### `docs/modules/DATA_INTEGRATION_AND_ETL.md`

The document accurately describes the synchronous pipeline, partial-load policy, uniqueness
index, retry requiring a new CSV, lifecycle, tenant scoping, and private-host configuration in
general. It is not fully accurate:

1. Its integration creation example uses `"WAREHOUSE_DB_PASSWORD"`, but the route and connector
   require the configured `ETL_SOURCE_SECRET_` prefix by default; that example is rejected.
2. It says “CSV and integration management require the admin role,” while the CSV
   `/imports/preview` endpoint only requires an authenticated tenant and does not require admin.
3. It says raw credentials must never be in integration config, but route validation blocks only
   keys exactly equal to `password`, `secret`, `token`, or `credentials` (case-folded). A
   connection-string-like field is not comprehensively detected.
4. It describes the connector as using a “read-only source” but there is no role-level verification
   that the supplied source database user is read-only. Read-only transaction mode is set by the
   client session.
5. It describes “Retry of a completed job” as idempotent; the API does return the completed
   report, while the actual retry endpoint requires a new upload for nonterminal CSV jobs. The
   direct service repeat-import test is not the HTTP retry endpoint.

### `docs/SECURITY_AND_TENANCY.md`

The checked-in document contains only eight topic headings/bullets (threat model, authentication,
tenant isolation, RBAC, secrets, audit, retention, fail-closed behavior). It supplies no detailed
rules that could establish the database connector, secret namespace, file retention, or tenant
source-import guarantees independently.

Complete checked-in text:

```text
1. Threat Model — assets, trust boundaries, threat actors, attack scenarios, and mitigations.
2. Authentication — registration policy, login, password hashing, JWT lifecycle, token validation, account/tenant status checks.
3. Tenant Isolation — tenant context derivation, database constraints, API isolation, file storage, vector search, caches, logs, and integrations.
4. RBAC — roles, permissions, resource-level authorization, approval permissions, and least privilege.
5. Secrets Management — environment variables, secret references, rotation, access controls, and prohibited secret storage.
6. Audit — events to record, actor identity, timestamps, tenant IDs, correlation IDs, immutability, and access controls.
7. Data Retention — retention periods, deletion, archival, backups, and tenant offboarding.
8. Fail-Closed Rules — behavior during authentication, authorization, database, policy, model, integration, and audit failures.
```

## 7. Independent risk assessment

“Verified” describes what source and the actual evidence establish, not what a test name or
documentation asserts.

| Area | Evidence | Verified | Remaining risk |
|---|---|---|---|
| Migration history | The missing `7f4c2a9d1e20` migration is represented by a no-op bridge; no historical source/schema manifest is present. | NOT VERIFIED | Existing DB ancestry cannot be reconstructed from this checkout; a fresh migration chain may not produce the Module 2 schema. |
| Tenant-scoped uniqueness | Migration and ORM declare unique `(tenant_id, import_fingerprint)`; PostgreSQL test checks same-tenant duplicate insert. | VERIFIED | Category/business identity is payload equality, not category-specific natural key; not all tenant-scope behaviors tested cross-tenant. |
| Fingerprint correctness | Sorted JSON + SHA-256 includes category and payload, excludes tenant; normalization is deterministic for implemented conversions. | PARTIALLY VERIFIED | Same payload can represent two legitimate repeated events; other natural-key duplicates may not match. |
| Concurrent duplicate prevention | Database unique index plus savepoint handling; test uses two connections sequentially. | PARTIALLY VERIFIED | A real overlapping transaction race was not exercised; all `IntegrityError`s are counted as duplicates. |
| PostgreSQL tenant isolation | Direct PostgreSQL-backed HTTP test creates two tenants and checks lists/details/errors/retry/cancel/integration access. | PARTIALLY VERIFIED | No source import A-to-B write test, client tenant override test, or guaranteed cleanup on assertion failure. |
| Transaction rollback | PostgreSQL trigger raises during insert; code checks failed status and no request. | PARTIALLY VERIFIED | Does not verify exact counters, error row, or audit transaction consistency. |
| Partial-load behavior | PostgreSQL-backed valid+invalid and repeat-import test checks counts/status and one row persisted. | VERIFIED | No explicit concurrent partial-load scenario; duplicate-in-same-file behavior is covered in unit-level validation, not PostgreSQL loading. |
| Connector network security | Approved host exact match, DNS resolution, address classification, opt-in private hostnames, connect timeout. | PARTIALLY VERIFIED | DNS rebinding possible; test does not exercise connection timeout; special IP edge cases/provider ranges are not exhaustively tested. |
| Secret handling | Variable-name regex, default prefix, generic connector errors, integration public response omits config. | PARTIALLY VERIFIED | Empty prefix can disable namespace restriction; any matching prefixed env var is tenant-selectable; no per-integration secret allowlist; connection-string-like config keys pass current exact-key check. |
| Retry behavior | API requires new upload for nonterminal CSV import and returns terminal completed report; fingerprint supports repeat suppression. | PARTIALLY VERIFIED | No test exercises failed-job HTTP retry with replacement upload; DB integration retry is a new import, not the retry route. |
| Test cleanup | Exact temporary tenant UUIDs are deleted in some tests; rollback fixture uses `finally`. | NOT VERIFIED | Fixed `DROP TABLE IF EXISTS module3_etl_source` can destroy unrelated data; other tests leak tenants/overrides if assertion fails. |

## 8. Exact unresolved risks

1. **Unsafe test database cleanup:** `test_real_postgres_extraction_and_loading` drops a fixed table
   name before test setup. Do not run it against a shared or valuable database until the test uses
   an unpredictable isolated schema/table and only drops objects it created.
2. **Concurrency test is not concurrent:** no overlapping inserts/transactions are created. The
   index is the right mechanism but its race behavior is not directly demonstrated by that test.
3. **Identity collisions:** payload fingerprinting can reject legitimate identical business
   events; source/category natural keys are not modeled.
4. **Timeout test false coverage:** it fails at loopback validation before opening a socket and
   therefore provides no evidence for `connect_timeout`.
5. **DNS time-of-check/time-of-use:** validated DNS answers are not pinned to the connection.
6. **Trusted private-host expansion:** Compose trusts `localhost` and `db` for private resolution.
   This is a deployment trust decision; production configuration must not inherit these defaults
   blindly.
7. **Source privilege is not verified:** the test uses the app's DB connection credentials as the
   source user. Client-side read-only transaction mode is not a substitute for provisioning a
   separate read-only database role.
8. **Secret namespace control:** default prefix limits lookup but is not a per-secret allowlist.
   Empty prefix configuration defeats the boundary; prefix configuration is not validated as
   non-empty or fixed to a trusted namespace.
9. **Historical migration completeness:** a no-op bridge resolves revision lookup but does not
   reproduce the missing Module 2 schema for a fresh database.
10. **Cleanup fragility:** tenant tests do not guarantee cleanup on assertion failures, and the
    cross-tenant test clears global dependency overrides only on success.
11. **Documentation discrepancies:** the connector example's secret reference is invalid under
    the default policy; preview authorization and read-only role assumptions are described too
    broadly.

## 9. Final recommendation

# NOT READY TO FREEZE MODULE 3

The tenant-scoped unique index is present and the loader uses savepoints, but source inspection
does not substantiate all prior freeze claims. The test titled for concurrency is sequential, the
timeout test never connects, one PostgreSQL test can drop an unrelated fixed-name table, database
source credentials are not verified as read-only, the migration bridge cannot establish fresh
Module 2 schema equivalence, and payload hashing is not a safe category-specific natural key.
These are material gaps for a security/code-review export and should be resolved or explicitly
accepted before freezing this module.

No behavior outside the code and evidence identified above is claimed to have been independently
verified.
