# Module 3: Data Integration and ETL

## Pipeline and request categories

Imports run synchronously through Extract -> Validate -> Transform -> Load -> Report.
The authenticated user's tenant is used for every import, error, integration, and business
request record. Imported request categories are stored using the six canonical domain names:
`purchase_request`, `customer_complaint`, `financial_transaction`, `employee_request`,
`vendor_invoice`, and `operational_issue`. The input alias `purchase` maps to
`purchase_request`; it does not create another request category.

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

Preview first with `/api/v1/imports/preview`. Valid rows are inserted into the existing
`business_requests` model; invalid row/field details are stored in `import_errors`.
`rejected_rows` counts distinct rejected rows, while `error_summary.total_errors` counts
individual validation errors.

## Duplicate and loading policy

Deduplication uses an optional category-specific natural identity, not the complete payload.
Identity mappings are:

| Canonical category | Identity field(s) |
|---|---|
| `purchase_request` | `external_request_id` |
| `customer_complaint` | `external_ticket_id` |
| `financial_transaction` | `external_transaction_id` |
| `employee_request` | `external_request_id` |
| `vendor_invoice` | `vendor_id`, `invoice_number` |
| `operational_issue` | `external_incident_id` |

If any identity component is mapped, all components for that category must be mapped and
non-empty. Values are normalized by the ETL field rules and hashed deterministically together
with the canonical category. The database enforces uniqueness on
`(tenant_id, request_type, import_identity_key)`. Repeated natural identities are skipped, not
overwritten; a duplicate in the same file is treated the same way. Rows with no configured
identity are not deduplicated, even if their payloads are identical. Existing legacy
`import_fingerprint` values are preserved. The forward recovery migration backfills
`import_identity_key` from legacy request payloads only when the canonical category and all
identity fields are verifiable. Rows without a complete supported identity remain unkeyed.
Duplicate identities within one tenant/category stop the migration with a deterministic report;
the migration does not merge or delete requests.

The migration also repairs the missing Module 2 baseline without editing the historical
no-op bridge. It creates the expected objects only when the complete Module 2 set is absent,
does nothing when the full expected schema matches, and refuses partial or incompatible states.
The recovery revision is forward-only; its downgrade deliberately fails rather than removing
business data or schema objects.

Loading is partially successful at the row-validation level: valid, non-duplicate requests
and row-level errors are committed together. A non-identity database error rolls back all new
requests and error rows from that attempt; the import is recorded as `failed` in a separate
transaction. `inserted_rows`, `skipped_rows`, and `rejected_rows` describe rows, not individual
field errors. The request inserts and completed status are committed atomically, so a failed
load transaction cannot persist a completed status.

## Retry and cancellation

Uploaded CSV bytes are not retained after processing. Retrying a failed CSV import requires a
replacement CSV upload; the API does not replay the original file. Each replacement attempt is
linked to its parent with `retry_of_id`. Concurrent or repeated retry requests for the same
failed attempt return the same child attempt, enforced by a tenant-scoped unique constraint.
Completed imports return their existing report. Failed database-source imports must be started
as new imports from the integration.

Imports are synchronous. The API can cancel only a `pending` job; it cannot interrupt a job
while extraction, validation, transformation, or loading is running. Terminal jobs cannot be
cancelled or resumed.

## PostgreSQL connector

The connector supports PostgreSQL only. It reads one configured table with a parameterized row
limit and selects only mapped source columns. Table and column names are restricted to simple
identifier syntax and composed with the PostgreSQL identifier API; no arbitrary SQL is accepted.
If the source table contains more rows than the configured maximum, extraction fails rather
than silently importing an arbitrary subset.

`APPROVED_DATABASE_HOSTS` is a mandatory exact-host allowlist and is empty by default. DNS
results are validated and a validated address is pinned for the connection. Loopback, private,
link-local, reserved, multicast, unspecified, and known cloud-metadata addresses are rejected
unless the exact hostname is separately trusted through `ALLOW_PRIVATE_DATABASE_HOSTS`.
Metadata addresses remain blocked. Neither `localhost` nor the Docker service name `db` is
trusted by default. Private-host and TLS-disable exceptions are deployment-level trust decisions,
not tenant settings.

The connector sets a read-only transaction and, for imports/tests with a configured table,
rejects write privileges on that table and database/schema administration privileges.
`connect_timeout` bounds the PostgreSQL connection attempt. DNS resolution runs in a separate
process with a three-second hard timeout; the resolver process is terminated if it exceeds that
limit.
TLS defaults to `verify-full`; `disable` is accepted only for an explicitly trusted private host.

Integrations store a non-secret secret alias. A server-controlled mapping authorizes aliases per
tenant, for example:

```text
ETL_SOURCE_SECRET_BINDINGS={"<tenant-uuid>":{"warehouse":"ETL_SOURCE_SECRET_WAREHOUSE"}}
ETL_SOURCE_SECRET_WAREHOUSE=<provisioned secret value>
```

The source variable must use the configured `ETL_SOURCE_SECRET_PREFIX`. A tenant cannot choose an
environment-variable name; only an administrator-provisioned tenant/alias binding is resolved.
Credentials are not accepted in integration configuration or returned by integration APIs.
Connector errors are sanitized and do not include the password.

Configure `APPROVED_DATABASE_HOSTS`, secret bindings, TLS, and any private-host exception in the
trusted deployment environment. Do not copy source credentials into API requests, logs, or
reports.

PostgreSQL test commands:

```bash
docker compose exec api python -m pytest -q backend/app/tests/test_data_ingestion_and_integrations.py
docker compose exec api python -m pytest -q backend/app/tests/test_data_ingestion_and_integrations.py -k real_postgres
docker compose exec api python -m pytest -q
```

Use an isolated PostgreSQL test database; do not run integration tests against the persistent
application database.

## Local file handling

Uploads are copied into a tenant-prefixed temporary directory and removed after processing.
Temporary paths are never returned. Upload bytes are not retained; retry therefore requires a
new upload.

## Lifecycle

Valid statuses are `pending`, `extracting`, `validating`, `transforming`, `loading`, `completed`,
`completed_with_errors`, `failed`, and `cancelled`. A job follows
`pending -> extracting -> validating -> transforming -> loading`, then completes, completes with
row errors, or fails. Terminal states do not transition again. Cancellation is exposed only for
pending jobs because active imports are synchronous.

## Tenant isolation

Tenant identity comes only from the authenticated JWT user. Import listing, retrieval, error
reports, integration retrieval, retries, cancellation, and business-request insertion are scoped
to that tenant. Cross-tenant resources return 404. CSV and integration management require the
`admin` role. Integration API responses omit host, database, username, table, and credentials.

## Troubleshooting

- `422 CSV must be UTF-8 encoded`: save the file as UTF-8.
- `422 CSV contains duplicate headers`: remove duplicate header names.
- `413`: raise `CSV_UPLOAD_LIMIT_BYTES` or reduce the file.
- `422 Database host is not approved`: add the exact host to `APPROVED_DATABASE_HOSTS`.
- `422 The configured source secret is unavailable`: provision the server-side secret binding
  and corresponding environment value.
- `Source table exceeds the configured row limit`: reduce the source selection or raise
  `CSV_ROW_LIMIT` within deployment limits.
