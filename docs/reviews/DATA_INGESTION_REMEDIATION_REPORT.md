# Module 3 Remediation and Verification Report

> Historical status: this report records the pre-recovery findings. The migration-history,
> legacy identity, and DNS blockers were subsequently addressed and re-tested. See the
> [final remediation report](./DATA_INGESTION_FINAL_REMEDIATION_REPORT.md) for the current evidence
> and recommendation.

## Executive result

**Recommendation: NOT READY TO FREEZE MODULE 3.**

ETL extraction/loading, tenant-scoped natural-key de-duplication, replacement-upload
retry semantics, transaction rollback, and PostgreSQL connector controls were hardened and
tested. The blocking issue is migration reproducibility: a clean migration chain reaches
`c9d14e6a8b30`, but `alembic check` reports missing workflow/approval schema objects that
belong to the absent historical `7f4c2a9d1e20` migration. The existing application database
has those objects and remains at `b8d42e1c4f90`; it was not migrated or otherwise written.

The existing no-op bridge was not changed. Git object inspection found a plausible
unreachable copy of a non-no-op `7f4c2a9d1e20` migration, and the live database has the
objects it describes, but that blob is not reachable from a commit or tree and its
provenance cannot be established. It is not safe to treat it as an authoritative migration
source or silently replace an applied revision.

## Scope, database safety, and Git

- Repository: `/Users/dev/projects/enterprise-ai-platform`
- Branch: `main`
- Starting commit: `5b6c7a849fae774f5b1679a02d3b1d8565292478`
- No commit was created.
- No Module 4 work was started.
- No application code tests or migration commands were directed at the persistent
  application database except read-only `alembic current` and metadata/count inspection.
- PostgreSQL write tests and migration experiments used a separate disposable PostgreSQL
  container with a tmpfs data directory and no published port or persistent volume.
- Both disposable test containers were stopped and removed after verification. The existing
  Compose named volume `enterprise-ai-platform_postgres_data` remains present.
- Persistent database read-only verification:

  ```text
  revision: b8d42e1c4f90
  tenants: 5
  users: 5
  business_requests: 0
  integrations: 1
  import_jobs: 0
  ```

- `docker compose ps` reported `enterprise-ai-api` up and `enterprise-ai-db` healthy.
- `docker compose config --quiet` succeeded.
- The worktree was not clean; earlier Module 3 remediation edits were present and were
  preserved. This turn adds the changes listed below. The prior
  `docs/reviews/DATA_INGESTION_FINAL_CODE_REVIEW.md` was left unchanged.

## Findings and disposition

| Area | Finding | Disposition |
|---|---|---|
| PostgreSQL extraction/loading | Prior connector did not complete a safe source-to-business-request load. | Implemented mapped-column extraction, ETL transformation/validation, loading to `business_requests`, row reports, and least-privilege checks. Verified against real PostgreSQL. |
| Source query scope | Selecting all table columns unnecessarily exposed un-mapped values to the ETL process. | Fixed to select only mapped columns using validated/quoted identifiers. A parameterized `LIMIT max_rows + 1` rejects oversized tables instead of importing an arbitrary subset. |
| Retry bytes and idempotency | Uploaded CSV bytes were not retained, while retry behavior was not explicit enough. | Contract now requires replacement upload for failed CSV imports. Original bytes are not retained. Retry attempts link to the parent; duplicate/concurrent attempts are constrained and return the same child attempt. |
| Import lifecycle/transactions | Failure and completion consistency needed stronger coverage. | Added stage-failure tests and persisted-failure handling. Request writes and completed status share one transaction; failed loads roll back request/error writes and are recorded as failed separately. |
| Counts | Rejected rows were counted as validation errors, so one row with multiple field errors inflated `rejected_rows`. | Fixed to count distinct rejected row numbers; `error_summary.total_errors` continues to count field errors. |
| Duplicate policy | Full-payload fingerprints could collapse separate real-world events or miss natural-key duplicates. | New imports use optional category-specific natural identities and a tenant/category-scoped unique index. No configured identity means no deduplication. Existing old fingerprint data is preserved, but is not backfilled to new identity keys; see unresolved risks. |
| Tenant isolation | Cross-tenant reads/actions needed real PostgreSQL coverage. | Added two-tenant PostgreSQL API tests covering import listing/retrieval, errors, integrations, source-test/import endpoints, retry, and cancellation resource IDs. |
| Connector secrets/network | Tenant input must not select arbitrary environment variables or bypass host/network controls. | Added tenant/alias-to-server-environment binding, explicit host allowlist, resolved-address validation/pinning, TLS policy, read-only transaction, and sanitized connector errors. DNS resolution has no independent timeout; see unresolved risks. |
| Migration history | The checked-in `7f4c2a9d1e20` bridge is a no-op; fresh migrations omit schema expected by current ORM. | **Unresolved blocker.** No historical file was altered and no database reset/stamp was performed. A safe recovery procedure is provided below. |
| Request categories | The import vocabulary must agree with the six domain categories. | Canonical storage remains `purchase_request`, `customer_complaint`, `financial_transaction`, `employee_request`, `vendor_invoice`, and `operational_issue`; `purchase` maps explicitly to `purchase_request`. |

## Migration review

The checked-in chain is:

```text
0c386b75639d
  -> 7f4c2a9d1e20 (no-op bridge)
  -> a31f7c4d9e62
  -> b8d42e1c4f90
  -> c9d14e6a8b30 (new)
```

### Historical bridge evidence

The checked-in [bridge migration](../../backend/migrations/versions/7f4c2a9d1e20_existing_module_2_revision.py)
has `revision = "7f4c2a9d1e20"`, `down_revision = "0c386b75639d"`, and empty `upgrade()` and
`downgrade()` functions. Reachable Git history shows the bridge as a no-op; there is no
reachable commit containing a non-no-op source for that revision. `git remote -v` returned
no configured remote. The bridge's docstring says the repository snapshot predates the
migration file for an already-applied revision. That is the repository's stated explanation,
not independently verified provenance.

`git fsck --full --no-reflogs --unreachable` did find unreachable blobs, including
`98c9524aa5e19b5b1f9ce984e51e207eea4bab82` and
`18a55cf1532ff2e02f85407bbf969c6120e24392`. Both contain a 136-line migration declaring
revision `7f4c2a9d1e20` and parent `0c386b75639d`. That candidate creates
`workflow_definitions`, adds workflow/approval columns and constraints, and adds
tenant-scoped indexes. These objects match the operations reported missing by fresh-schema
`alembic check`.

The candidate source is only an unreachable blob, with no reachable commit/tree provenance.
It is evidence of a possible original migration, not proof that this exact file was applied
or approved. The current persistent database has the candidate's expected columns,
constraint names, and index definitions; the checked migration version is `b8d42e1c4f90`.
This confirms the present schema shape for those inspected objects, but cannot prove how
they were created or whether every historical data transformation occurred.
Read-only checks found zero `agent_tasks` rows with a null/invalid `attempt_count`, zero
`approval_tasks` rows missing `created_at`, zero `workflow_runs` rows missing `metadata`, and
all five inspected unique/foreign-key constraints validated. This is data-state evidence,
not proof that the candidate migration produced it.

### Fresh migration and live schema results

On a new disposable PostgreSQL database:

- `alembic upgrade head`: succeeded through `c9d14e6a8b30`.
- `alembic current`: `c9d14e6a8b30 (head)`.
- `alembic heads`: `c9d14e6a8b30 (head)`.
- `alembic check`: **failed**. Autogenerate detected missing Module 2/workflow/approval
  objects, including `workflow_definitions`, workflow and approval columns/constraints,
  `request_events`/`workflow_runs` foreign keys, and indexes.

The persistent database's `alembic current` returned `b8d42e1c4f90`; it was deliberately
not upgraded. Read-only catalog checks found the expected candidate migration columns,
indexes, and constraint names there. The discrepancy means the committed chain cannot
reproduce the current expected schema from empty state.

### New migration and data preservation

Added [c9d14e6a8b30](../../backend/migrations/versions/c9d14e6a8b30_module_3_identity_and_retry.py),
parented to `b8d42e1c4f90`. It adds nullable `business_requests.import_identity_key`,
unique `(tenant_id, request_type, import_identity_key)`, `import_jobs.retry_of_id`, a
tenant-scoped unique constraint on `(tenant_id, retry_of_id)`, and a composite
tenant/parent foreign key.

The migration intentionally retains the pre-existing nullable
`business_requests.import_fingerprint` column and its tenant-scoped unique index. A
disposable migration test downgraded only the disposable database to `b8d42e1c4f90`,
inserted a synthetic request with a legacy fingerprint, upgraded to head, and verified the
request, fingerprint, and original index remained. No existing records were deleted by
upgrade.

Downgrade removes the new identity key and retry-link columns/constraints; values stored in
those new fields are therefore lost on downgrade. The legacy fingerprint column/index is
preserved. This is an intentional destructive downgrade for Module 3-added metadata and
must be considered before any rollback.

### Safe migration recovery procedure

Do not reset, stamp, or upgrade the persistent database to work around this finding. Do not
replace an applied historical revision based only on the unreachable blob. Before freezing:

1. Authenticate the candidate `7f4c2a9d1e20` source against a release artifact, original
   change/PR, or other authoritative record. Compare its exact DDL and data effects with the
   live schema and deployment history.
2. Keep the historical file immutable. If the source cannot be authenticated, add a new
   forward recovery migration with a preflight that checks complete expected object shapes:
   it should create only missing objects on a fresh install, accept an exact already-present
   schema on an existing install, and fail loudly on partial or conflicting schema.
3. Test that forward migration on a fresh disposable PostgreSQL database and a restored,
   schema-only clone of the persistent database. Verify `alembic check`, row preservation,
   and downgrade boundaries there.
4. Take and verify a restorable backup before any production rollout. Do not stamp a revision
   or run a repair migration against the current database until the recovery plan has been
   reviewed and approved.

## ETL, identity, and transaction behavior

`transform_and_validate` canonicalizes the six request categories and maps `purchase` to
`purchase_request`. Natural identity fields are defined in
[csv_etl.py](../../backend/app/data_ingestion/csv_etl.py):

- `purchase_request`: `external_request_id`
- `customer_complaint`: `external_ticket_id`
- `financial_transaction`: `external_transaction_id`
- `employee_request`: `external_request_id`
- `vendor_invoice`: `vendor_id` plus `invoice_number`
- `operational_issue`: `external_incident_id`

If a category's identity is configured, every component must be mapped and present.
Normalization is deterministic for the mapped ETL values; the hash covers canonical request
category plus identity values, not tenant. The database index supplies tenant scoping.
Therefore separate tenants may use the same external identity, and distinct categories do not
collide. Identical payloads with no configured natural key remain distinct requests.

Per-row savepoints allow the exact named identity uniqueness constraint to be treated as a
skipped duplicate. Other integrity errors are not mislabeled as duplicates. Valid,
non-duplicate rows and validation errors are committed in one transaction. A transaction
failure rolls back all new requests and row errors from that attempt, then records a failed
job separately. Completed status and request inserts cannot commit independently.

Retry only accepts a failed CSV import and requires replacement bytes. Parent linkage is
tenant-scoped and unique. PostgreSQL row locking plus the unique constraint protects
concurrent retry attempts; repeated attempts return the stored child job. Active imports are
synchronous and cannot be interrupted; cancellation is pending-only.

## Connector security

Implementation: [postgres_connector.py](../../backend/app/integrations/postgres_connector.py),
[integrations.py](../../backend/app/api/routes/integrations.py),
[imports.py](../../backend/app/api/routes/imports.py), and
[config.py](../../backend/app/core/config.py).

- `APPROVED_DATABASE_HOSTS` is an exact hostname allowlist and defaults empty. The connector
  validates the hostname, resolves it, validates all returned addresses, and pins a validated
  address as `hostaddr` while retaining the hostname for TLS verification.
- Loopback, private, link-local, reserved, multicast, unspecified, and known cloud metadata
  addresses are denied unless the exact host is deployment-trusted through
  `ALLOW_PRIVATE_DATABASE_HOSTS`; known metadata addresses remain denied. `localhost` and
  Docker hostname `db` are not trusted by default.
- Table names and mapped column names are syntax-validated and composed with `psycopg.sql`
  identifiers. Row limits are parameters. There is no arbitrary SQL input.
- Source imports enforce `SET TRANSACTION READ ONLY`; configured source roles are checked
  for write privileges on the configured table and database/schema administration rights.
- TLS defaults to `verify-full`; disabling TLS requires an explicitly trusted private host.
  PostgreSQL connection attempts use `connect_timeout` (default five seconds). The
  preceding system `getaddrinfo` DNS lookup has no separate timeout.
- Secret resolution requires an administrator-controlled JSON binding from tenant UUID and
  alias to an environment variable under the server-configured prefix. Tenant configuration
  cannot choose an environment variable by itself. Raw credentials are excluded from API
  configuration/responses; connector errors are generic and do not include passwords.

## PostgreSQL test evidence

The full Module 3 test module was run with both `DATABASE_URL` and
`M3_TEST_DATABASE_URL` pointed at the isolated disposable PostgreSQL database:

```text
31 passed, 2 warnings
```

The separate real-PostgreSQL selection was:

```text
12 passed, 19 deselected, 2 warnings
```

Those real-PostgreSQL cases were:

- `test_real_postgres_extraction_and_loading` — actual source table extraction through a
  restricted database role, mapped-column selection, ETL loading to `business_requests`,
  repeat-import duplicate handling, and row-limit rejection.
- `test_postgres_source_table_cleanup_runs_after_operation_failure` — temporary table is
  dropped even when the test operation raises.
- `test_real_postgres_tenant_isolation_and_cross_tenant_access` — two tenant records and
  API-level cross-tenant import/error/integration/retry/cancel/source endpoint denial.
- `test_real_postgres_tenant_scoped_import_uniqueness_and_rollback` — two simultaneous
  PostgreSQL connections race on a unique identity; one insert wins and one conflicts, while
  another tenant/category can use the same key.
- `test_real_postgres_identical_events_without_identity_are_retained` — identical rows with
  no natural identity both load.
- `test_real_postgres_natural_identity_is_tenant_scoped` — repeated identity is skipped for
  one tenant, while another tenant/category remains independent.
- `test_real_postgres_partial_load_invalid_duplicate_and_retry` — valid, invalid, duplicate,
  and retried rows produce matching results and counts.
- `test_real_postgres_non_identity_integrity_failure_is_not_skipped` — non-identity FK
  failure is fatal, not counted as a duplicate.
- `test_real_postgres_trigger_failure_rolls_back_and_cleans_up` — a real PostgreSQL trigger
  fails insertion; the import fails and inserted rows roll back; trigger/function are removed.
- `test_real_postgres_retry_requires_upload_and_is_concurrency_safe` — retry without bytes
  is rejected; invalid category is 422; concurrent replacement-upload retries create one
  child and one business request.
- `test_real_postgres_cancelled_job_cannot_be_retried` — cancelled job cannot be retried.

`test_connector_timeout_waits_for_a_real_postgres_handshake` uses a local test TCP server
that stalls during a PostgreSQL handshake; it verifies the connection timeout path, but it
is **not** a PostgreSQL integration test. DNS, loopback/private-address policy tests use
controlled resolver results; they do not scan arbitrary networks.
The resolver/secret/redaction unit coverage includes
`test_secret_prefix_and_tenant_allowlist_fail_closed`,
`test_connector_pins_validated_ip_and_keeps_tls_hostname`,
`test_resolved_host_policy_covers_ipv4_ipv6_and_mixed_dns`, and
`test_connector_connection_error_redacts_source_secret`.

The suite verified temporary source tables, restricted roles, and trigger/function cleanup.
Tenant-created records are deleted by scoped cleanup fixtures. A singleton global `admin`
role may remain in the disposable test database as normal application seed data.

## Exact validation results

| Command/check | Result |
|---|---|
| `docker compose config --quiet` | Passed |
| `docker compose ps` | API up; persistent DB healthy |
| `python -m compileall -q backend/app` | Passed |
| Fresh disposable `alembic upgrade head` | Passed; reached `c9d14e6a8b30` |
| Fresh disposable `alembic current` | `c9d14e6a8b30 (head)` |
| Fresh disposable `alembic heads` | `c9d14e6a8b30 (head)` |
| Fresh disposable `alembic check` | **Failed** due to missing historical Module 2/workflow/approval schema objects |
| `python -m pytest -q backend/app/tests/test_data_ingestion_and_integrations.py` | 31 passed, 2 warnings |
| `python -m pytest -q backend/app/tests/test_data_ingestion_and_integrations.py -k 'real_postgres or postgres_source_table_cleanup'` | 12 passed, 19 deselected, 2 warnings |
| Full `python -m pytest -q` | 54 passed, 2 warnings |
| Persistent DB `alembic current` | `b8d42e1c4f90`; no migration was applied |

Warnings were Starlette/httpx deprecation and FastAPI's deprecated 422 status constant; no
test failed because of either warning.

No actual source passwords, tokens, application connection strings, or test database
connection strings are included in this report.

## Exact unresolved risks

1. **Migration history remains the freeze blocker.** Empty installs do not reproduce the
   workflow/approval schema expected by current ORM metadata. The unreachable candidate
   migration cannot be trusted without authoritative provenance. A forward recovery migration
   and fresh/schema-clone validation remain outstanding.
2. **Existing imported requests are not re-keyed.** The new migration preserves legacy
   `import_fingerprint` data, but old rows do not receive category-specific
   `import_identity_key` values. If an old imported row has a natural identifier, a later
   import with that identifier can create another row. The current persistent database has
   zero `business_requests`, but other deployments must assess/backfill this before rollout.
3. **DNS lookup is not bounded.** PostgreSQL connection timeout does not apply to the
   synchronous system resolver call before `connect()`. Deploy with a trusted, bounded
   resolver or implement a separately bounded resolver before exposing this connector to
   unreliable DNS.
4. **No persistent database migration/upgrade test was performed.** The real database was
   intentionally left at `b8d42e1c4f90`. Its catalog was inspected read-only.
5. **Source tenant separation coverage is endpoint-level.** Tests verify per-tenant secret
   authorization and reject another tenant's integration/import identifiers, plus use a real
   read-only source role. They do not provision two independent source PostgreSQL servers
   with different tenant credentials in one test.
6. **No source row ordering is guaranteed.** The connector reads a complete table only when
   it is within the configured maximum, but without an `ORDER BY`; source-derived row
   numbers can vary with PostgreSQL's row order.

## Changed files

Application/configuration:

- `.env.example`
- `docker-compose.yml`
- `backend/app/core/config.py`
- `backend/app/integrations/postgres_connector.py`
- `backend/app/api/routes/integrations.py`
- `backend/app/api/routes/imports.py`
- `backend/app/data_ingestion/csv_etl.py`
- `backend/app/data_ingestion/service.py`
- `backend/app/models/entities.py`
- `backend/app/tests/test_data_ingestion_and_integrations.py`

Migration and documentation:

- `backend/migrations/versions/c9d14e6a8b30_module_3_identity_and_retry.py` (new)
- `docs/modules/DATA_INTEGRATION_AND_ETL.md`
- `docs/SECURITY_AND_TENANCY.md`
- `docs/reviews/DATA_INGESTION_REMEDIATION_REPORT.md` (this report)

No historical migration was changed. The prior
`docs/reviews/DATA_INGESTION_FINAL_CODE_REVIEW.md` was not modified.
