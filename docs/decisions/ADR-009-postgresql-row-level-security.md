# ADR-009: Defer PostgreSQL Row-Level Security Until Tenant Context Is Transaction-Safe

- **Status:** Accepted for release-hardening scope; implementation deferred
- **Date:** 2026-12-10
- **Decision owners:** Product/security owner and database owner

## Context

The application is a FastAPI modular monolith using SQLAlchemy sessions from a pooled engine. `backend/app/db/session.py` configures a pool (`pool_size=5`, `max_overflow=10`) and yields one session per request. The application derives tenant identity from the authenticated user's database row and applies tenant predicates in API/service queries. The Alembic environment creates its own `NullPool` engine.

No PostgreSQL RLS policies or transaction-scoped tenant context exist. Therefore, tenant isolation is an application-layer control, reinforced by tenant-aware foreign keys and constraints, but not a database-enforced row boundary.

## Decision

Do not add RLS as a quick release patch. The present session lifecycle commits and rolls back within service methods, and tenant identity is resolved through a database lookup during authentication. RLS would require a trusted tenant context to be installed for every transaction before tenant-owned row access, including after commits, in pooled connections, and in test, migration, and operational paths. A partial policy set or connection-scoped `SET` could deny valid work or leak one tenant's context into another pooled checkout.

Keep the current server-derived tenant predicates. Add object-level authorization at exposed reads and writes, and describe the residual database-level gap explicitly. This decision does not claim database-level tenant isolation.

## Threats not fully mitigated

- A future query that omits a tenant predicate can expose another tenant's rows.
- A compromised application process or application database credential can query tenant rows directly.
- Database operators with owner/superuser privileges can read or modify tenant records.
- A bug in a raw SQL query or maintenance script can bypass application filters.

Composite tenant foreign keys and tenant-scoped uniqueness constraints prevent many invalid relationships but do not replace row-level access policies.

## Required implementation plan

1. Inventory every tenant-owned table, including request, workflow, decision, approval, audit, automation, integration, ETL, knowledge/vector, model, and model-improvement data.
2. Define a narrowly scoped PostgreSQL function/policy contract for setting tenant context and for explicit, auditable administrative/background access.
3. Install tenant context with transaction-local semantics on every transaction. Prove it is re-applied after each commit/rollback and cannot survive pool check-in.
4. Resolve the authenticated tenant from a signed claim, then verify the user/tenant is active before serving tenant data; ensure the bootstrap lookup does not require an unset tenant policy.
5. Apply `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` as appropriate, with policies for all tenant-owned tables and explicit service-role behavior. The runtime role must not own protected tables or have `BYPASSRLS`.
6. Run migrations and all PostgreSQL-backed tests against disposable databases; test allowed and denied direct SQL for every table family, pooled connection reuse, background/admin paths, role changes, and migration rollback.
7. Verify app, migration, backup, and operator credentials are distinct and document their RLS bypass powers.

## Acceptance criteria

- A query missing a tenant predicate still cannot read or mutate another tenant's rows under the runtime database role.
- A single pooled connection reused sequentially by two tenants cannot retain the first tenant's context.
- Tenant context is installed before every transaction and is cleared at transaction end.
- Explicit background/admin access is least-privilege, audited, and covered by tests.
- Disposable PostgreSQL tests prove allowed and denied access across every tenant-owned table family.
- A populated migration rehearsal and rollback review show policy changes preserve existing tenant data.

Until those criteria are met, tenant isolation remains application-enforced and PostgreSQL RLS remains an open production-hardening requirement.
