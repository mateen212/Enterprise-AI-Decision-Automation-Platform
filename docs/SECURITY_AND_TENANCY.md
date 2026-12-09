1. Threat Model — assets, trust boundaries, threat actors, attack scenarios, and mitigations.
2. Authentication — registration policy, login, password hashing, JWT lifecycle, token validation, account/tenant status checks.
3. Tenant Isolation — tenant context derivation, database constraints, API isolation, file storage, vector search, caches, logs, and integrations.
4. RBAC — roles, permissions, resource-level authorization, approval permissions, and least privilege.
5. Secrets Management — environment variables, secret references, rotation, access controls, and prohibited secret storage.
6. Audit — events to record, actor identity, timestamps, tenant IDs, correlation IDs, immutability, and access controls.
7. Data Retention — retention periods, deletion, archival, backups, and tenant offboarding.
8. Fail-Closed Rules — behavior during authentication, authorization, database, policy, model, integration, and audit failures.

## Module 3 PostgreSQL source boundary

PostgreSQL integration configuration is tenant-scoped, but source network and secret policy is
deployment-controlled. `APPROVED_DATABASE_HOSTS` must explicitly allow a hostname; a separate
`ALLOW_PRIVATE_DATABASE_HOSTS` exception is required before that hostname may resolve to private,
loopback, or link-local addresses. The connector checks every DNS answer and pins a validated
address. Known cloud metadata addresses remain denied. `localhost` and Docker's `db` service
hostname are not trusted by defaults.

Source-secret aliases resolve only through `ETL_SOURCE_SECRET_BINDINGS`, an administrator-managed
mapping from tenant ID and alias to an environment variable under the configured secret prefix.
Tenant API input cannot specify an arbitrary environment-variable name or include raw
credentials. Never return resolved credentials in API responses or reports.

Source reads use identifier-composed table/column names, parameterized row limits, a read-only
transaction, and write/admin privilege checks on the configured table and database/schema.
DNS lookup runs in a separate process with a three-second hard timeout; the resolver process is
terminated on timeout. The PostgreSQL `connect_timeout` separately bounds the connection
attempt. The import is synchronous; the public cancellation endpoint only cancels pending jobs.
CSV content is temporary and is not retained for retries.

The forward schema-recovery migration backfills natural identities only for supported categories
with complete string identity fields. Missing or invalid identities remain NULL. Same-tenant,
same-category collisions block the migration with stable row IDs; no request is merged or deleted.