# Module 3 Final Remediation Report

## Executive result

**Recommendation: READY TO FREEZE MODULE 3.**

The three remaining blockers from the prior review are addressed in code and verified against
isolated PostgreSQL databases:

1. A forward-only recovery migration reconstructs the missing Module 2 schema from the current
   ORM contract, accepts a complete matching existing schema, and refuses partial or
   incompatible states.
2. Legacy request identities are backfilled deterministically. Collisions stop the migration
   before updates and are not resolved by merging or deleting rows.
3. DNS lookup uses a separate process with a hard three-second timeout. The child process does
   not inherit environment variables.

The persistent application database was **not migrated or written**. Read-only inspection
confirmed revision `b8d42e1c4f90` and 23 public base tables. The migration results below are from
a fresh disposable PostgreSQL database and a schema-only clone of the persistent database.
Freezing the code is not approval to apply it directly to production; follow the deployment
backup and migration procedure.

## Scope and database safety

- Repository: `/Users/dev/projects/enterprise-ai-platform`
- Branch and starting commit: `main`, `35ef063d72989b8332d1ffc77bcc145c0c95c765`
- No commit was created. No Module 4 work was started.
- No historical migration was modified.
- All migration and PostgreSQL test writes used disposable PostgreSQL 17 containers on a
  dedicated Docker network with `/var/lib/postgresql/data` mounted as tmpfs, no persistent
  volumes, and no published ports.
- The production Compose database remained at `b8d42e1c4f90`; its named volume was left intact.
  Only read-only catalog/revision queries and a schema-only `pg_dump` were run against it.
- Test-only passwords, application secrets, and connection strings are omitted from this report.

## Migration history and recovery

The checked-in [Module 2 bridge](../../backend/migrations/versions/7f4c2a9d1e20_existing_module_2_revision.py)
states that this repository snapshot predates the migration file for an already-applied
revision. That statement explains the missing historical source in the repository; its
original provenance and exact contents cannot be authenticated from this checkout. The bridge
was not changed, and no unreachable Git object was used as migration authority.

Added [revision `d3e2f1a4c6b8`](../../backend/migrations/versions/d3e2f1a4c6b8_module_2_schema_recovery_and_identity_backfill.py),
parented to `c9d14e6a8b30`. It reconstructs the Module 2 objects represented in current ORM
metadata:

- `workflow_definitions`, its columns, tenant foreign key, primary/unique constraints, and
  tenant/enabled index.
- `request_events` actor/state/reason columns and the tenant-scoped actor foreign key.
- `workflow_runs` definition/current-step/failure/metadata columns and its tenant-scoped
  definition foreign key.
- `agent_tasks` attempt/timestamp/failure columns and tenant/run/task uniqueness.
- `approval_tasks` comments/due-date/decision-actor/created-at columns and tenant/status index.
- `business_requests` tenant/creator and tenant/type indexes.

The migration validates existing types, nullability, server defaults, constraint signatures,
and index definitions. It creates the expected set only when all expected objects are absent,
does nothing when the full expected set is present and compatible, and raises on partial,
renamed-equivalent, or incompatible states. It uses transactional PostgreSQL DDL. Its downgrade
intentionally raises rather than dropping schema or identity data.

### Migration test results

| Scenario | Actual result |
|---|---|
| Empty PostgreSQL database: `alembic upgrade head` | Passed; reached `d3e2f1a4c6b8` |
| Fresh database: `alembic check` | Passed; no new upgrade operations |
| Schema-only clone of the persistent database at `b8d42e1c4f90`, with a synthetic legacy request: upgrade and `alembic check` | Passed; reached `d3e2f1a4c6b8`; schema check clean |
| Clone request data | Existing `import_fingerprint` remained unchanged; a supported legacy natural identity was backfilled |
| Duplicate legacy identities | Expected failure with deterministic tenant/category/key/request-ID report; revision remained `b8d42e1c4f90`, both rows remained, and the `c9` DDL rolled back |
| Partial existing schema (one expected index deliberately absent) | Expected refusal naming the missing index; revision remained `b8d42e1c4f90` |
| `alembic downgrade -1` on a disposable migrated database | Expected refusal; recovery migration is forward-only |

These results establish a fresh-install path and a full existing-schema-clone path without
claiming that the persistent database itself was upgraded.

## Legacy identity backfill

The migration mirrors the runtime identity rules for the six canonical request categories:

| Category | Identity fields |
|---|---|
| `purchase_request` | `external_request_id` |
| `customer_complaint` | `external_ticket_id` |
| `financial_transaction` | `external_transaction_id` |
| `employee_request` | `external_request_id` |
| `vendor_invoice` | `vendor_id`, `invoice_number` |
| `operational_issue` | `external_incident_id` |

Only complete string values are considered. Values are trimmed and hashed as compact,
sorted, ASCII JSON containing the canonical category and identity fields. Tenant identity is
not part of the hash; the database uniqueness key remains
`(tenant_id, request_type, import_identity_key)`. This matches the ETL identity hash and lets
different tenants or categories reuse the same external value.

Rows with missing, malformed, unsupported, or non-string identity data remain unkeyed.
Same-tenant/category collisions are collected and reported in stable order before any backfill
updates run. The migration never chooses a winner, merges payloads, deletes requests, or changes
legacy fingerprints. The idempotency, tenant/category scoping, fingerprint preservation, and
collision-with-no-updates behavior were tested against PostgreSQL.

## Connector DNS hardening

[The connector](../../backend/app/integrations/postgres_connector.py) starts a fixed resolver
script using the current Python executable, passes only the validated hostname, clears the
child environment, and applies a three-second `subprocess.run` timeout. Python terminates and
waits for the resolver process on timeout. Resolver output and errors are sanitized before
being returned. All returned addresses are validated; the chosen address is pinned as
`hostaddr`, while the configured hostname remains the TLS hostname.

The existing exact hostname allowlist, trusted deployment-only private-host exception,
loopback/private/link-local/reserved/multicast/unspecified/metadata checks, and separate
PostgreSQL connection timeout remain in force. `localhost` and Docker service name `db` are not
trusted by default. Private-host and TLS-disable exceptions remain high-trust deployment
settings, not tenant configuration.

The tests cover an intentionally stalled resolver process and verify the child cannot read a
test source-secret environment variable. The stalled resolver test passed within its two-second
upper bound with a configured 0.1-second timeout.

## PostgreSQL integration test evidence

The PostgreSQL tests ran against the disposable `m3_test` database, not SQLite or the persistent
database. The `-k real_postgres` selection completed with **13 passed, 22 deselected**. Twelve
selected functions use the actual PostgreSQL test database; the thirteenth,
`test_connector_timeout_waits_for_a_real_postgres_handshake`, uses a local TCP test server and
is not a PostgreSQL integration test. The full suite also executes
`test_postgres_source_table_cleanup_runs_after_operation_failure` against PostgreSQL. Relevant
real-database test functions include:

- `test_real_postgres_extraction_and_loading` — real PostgreSQL source extraction and platform
  loading.
- `test_real_postgres_tenant_isolation_and_cross_tenant_access` — two-tenant API/resource
  isolation.
- `test_real_postgres_tenant_scoped_import_uniqueness_and_rollback` — concurrent unique-key
  enforcement and tenant/category scoping.
- `test_real_postgres_identical_events_without_identity_are_retained` and
  `test_real_postgres_natural_identity_is_tenant_scoped` — no-identity retention and natural-key
  deduplication.
- `test_real_postgres_legacy_identity_backfill_is_scoped_and_idempotent` and
  `test_real_postgres_legacy_identity_collision_fails_without_updates` — migration identity
  behavior.
- `test_real_postgres_partial_load_invalid_duplicate_and_retry` — partial row validation and
  retry idempotency.
- `test_real_postgres_non_identity_integrity_failure_is_not_skipped` and
  `test_real_postgres_trigger_failure_rolls_back_and_cleans_up` — database failures, rollback,
  and trigger cleanup.
- `test_real_postgres_retry_requires_upload_and_is_concurrency_safe` and
  `test_real_postgres_cancelled_job_cannot_be_retried` — retry contract, concurrency, and
  cancellation.

The separate DNS/secret-isolation selection completed with **2 passed, 33 deselected**. The
full suite completed with **58 passed**. Both suite runs reported two existing framework
deprecation warnings (Starlette/httpx and FastAPI's deprecated 422 constant); there were no
test failures.

## Final verification

| Check | Result |
|---|---|
| `docker compose config --quiet` | Passed |
| `docker compose ps` | API running; persistent PostgreSQL healthy |
| `python3 -m compileall` for changed Python files | Passed |
| `git diff --check` | Passed |
| Fresh isolated PostgreSQL `alembic upgrade head` + `alembic check` | Passed |
| Isolated schema-clone `alembic upgrade head` + `alembic check` | Passed |
| Isolated `alembic current` / `alembic heads` | Both `d3e2f1a4c6b8 (head)` |
| `-k real_postgres` selection | 13 passed, including 12 PostgreSQL-backed functions and one local TCP handshake test |
| Full `pytest -q` | 58 passed, 2 warnings |
| Persistent database revision after verification | `b8d42e1c4f90` (read-only verified) |

## Remaining limitations

1. The original source/provenance of the missing `7f4c2a9d1e20` migration remains
   unauthenticated. The forward recovery migration is based on current ORM metadata and was
   validated against a schema-only clone of the persistent database.
2. Legacy rows without a complete supported identity remain unkeyed, so future imports cannot
   deduplicate those rows by natural identity. Any collision blocks the migration and requires
   domain-owner review; there is no automated merge or winner selection.
3. The DNS timeout is fixed at three seconds rather than deployment-configurable. Slow but
   legitimate resolvers fail closed.
4. The persistent database was intentionally not migrated. Production rollout still requires a
   verified backup, a maintenance window, and the normal forward migration procedure.
5. The recovery revision cannot be downgraded. Recovery from a later deployment problem requires
   a verified restore or another forward migration.

## Changed files

- `backend/app/integrations/postgres_connector.py`
- `backend/app/tests/test_data_ingestion_and_integrations.py`
- `backend/migrations/versions/d3e2f1a4c6b8_module_2_schema_recovery_and_identity_backfill.py`
- `docs/modules/DATA_INTEGRATION_AND_ETL.md`
- `docs/SECURITY_AND_TENANCY.md`
- `docs/reviews/DATA_INGESTION_REMEDIATION_REPORT.md`
- `docs/reviews/DATA_INGESTION_FINAL_REMEDIATION_REPORT.md`
