# Module 3: Data Integration and ETL

## Implemented pipeline

The synchronous ETL pipeline is Extract -> Validate -> Transform -> Load -> Report. Every job is
owned by the authenticated tenant and is processed with tenant-derived identity.

## CSV imports

CSV uploads must be UTF-8, use unique non-empty headers, and end in `.csv`. The upload-size and
row-count limits default to 10 MB and 10,000 rows. Configure them with
`CSV_UPLOAD_LIMIT_BYTES` and `CSV_ROW_LIMIT`.

Example:

```bash
curl -H "Authorization: Bearer $TOKEN" \
  -F "file=@data/sample/purchase_requests.csv" \
  -F "request_type=purchase_request" \
  -F 'mapping={"title":"title","description":"description","amount":"amount","currency":"currency","requester_email":"requester_email"}' \
  http://localhost:8000/api/v1/imports
```

Preview first with `/api/v1/imports/preview`. Validated rows are inserted as existing
`business_requests`; invalid rows are reported in `import_errors`.

## Duplicate policy

Duplicate records are identified by the canonical tenant, request type, and normalized payload.
Duplicate rows in one file are rejected. An already imported record is skipped rather than
updated or overwritten. Retry of a completed job is idempotent and does not reinsert records.
Retry is explicit and does not retain uploaded CSV bytes. `POST /imports/{id}/retry`
requires a new CSV upload for non-terminal imports. Completed imports return the existing
report without creating a new job. Database-source imports are rerun with a new
`POST /imports` request using `integration_id`.

Loading is partial: valid, non-duplicate rows are committed together with a report for
invalid rows and existing duplicates. A database transaction failure rolls back all new
requests and marks the import failed. Duplicate rows are skipped and never overwritten.
Database-backed tenant-scoped uniqueness protects imported records by
`(tenant_id, import_fingerprint)`. The fingerprint is canonicalized from request type and
normalized payload. PostgreSQL savepoints handle uniqueness conflicts per row, and no
application-only `SELECT` followed by `INSERT` is relied upon.

## PostgreSQL connector

The initial database connector is PostgreSQL-only. It stores non-secret configuration and a
secret reference in `integrations`. Password values must come from an environment variable named
by the secret reference. The connector uses a timeout, sets read-only transaction mode, restricts
hosts with `APPROVED_DATABASE_HOSTS`, and only permits identifier-style table names.

Create an integration:

```bash
curl -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{
    "name":"Warehouse",
    "provider":"postgresql",
    "secret_reference":"WAREHOUSE_DB_PASSWORD",
    "config":{
      "host":"db",
      "port":5432,
      "database":"enterprise_ai",
      "username":"readonly",
      "table":"public.purchase_requests"
    }
  }' \
  http://localhost:8000/api/v1/integrations
```

Set `WAREHOUSE_DB_PASSWORD` in the secure runtime environment. Never put the password in API
configuration or reports.
Source secret names must use `ETL_SOURCE_SECRET_` and can be restricted with
`ETL_SOURCE_SECRET_PREFIX`. Private, loopback, link-local, reserved, and cloud-metadata
resolution is rejected unless the exact hostname is explicitly listed in
`ALLOW_PRIVATE_DATABASE_HOSTS`. `APPROVED_DATABASE_HOSTS` remains mandatory.

PostgreSQL test commands:

```bash
docker compose exec api python -m pytest -q backend/app/tests/test_module3_etl.py
docker compose exec api python -m pytest -q backend/app/tests/test_module3_etl.py -k real_postgres
docker compose exec api python -m pytest -q
```

## Local file handling

Uploads are read into a tenant-prefixed temporary directory and deleted after processing.
Temporary paths are never returned. Upload bytes are not retained, so this implementation
requires a new upload to retry a failed or cancelled CSV import.

## Lifecycle

Valid states are `pending`, `extracting`, `validating`, `transforming`, `loading`, `completed`,
`completed_with_errors`, `failed`, and `cancelled`. Terminal states cannot transition again.
Database transaction failure marks the import failed; it does not mark it completed.

## Security

Tenant identity comes only from the authenticated JWT user. Import and integration queries are
tenant scoped. Cross-tenant resources return 404. CSV and integration management require the
`admin` role. Integration GET responses omit host, database, username, password, and table details.

## Troubleshooting

- `422 CSV must be UTF-8 encoded`: save the file as UTF-8.
- `422 CSV contains duplicate headers`: remove duplicate header names.
- `413`: raise `CSV_UPLOAD_LIMIT_BYTES` or reduce the file.
- `422 Database host is not approved`: add an exact host to `APPROVED_DATABASE_HOSTS`.
- `422 The configured environment secret is unavailable`: set the secret environment variable.
