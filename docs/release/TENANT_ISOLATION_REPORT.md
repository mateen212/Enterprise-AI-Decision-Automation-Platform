# Tenant Isolation Report

**Review date:** 2026-12-11

## Controls verified in code

- Tenant identity is derived from the authenticated user dependency. The new [request access helper](../../backend/app/identity/authorization.py#L10) checks tenant-scoped request lookup before granting owner or role-based access.
- Request/attachment reads, workflow status/events/tasks, analysis reads/writes, and ML prediction operations now call the object authorization boundary. Automation, integration, and import read APIs require tenant admin.
- The schema uses tenant-aware foreign keys, uniqueness constraints, and indexes. Two-tenant synthetic request, attachment, and knowledge metadata rows survived the populated migration rehearsal.
- PostgreSQL RLS is **not implemented**. Tenant isolation therefore relies on server-derived tenant identity and application predicates. This is not database-level isolation. See [ADR-009](../decisions/ADR-009-postgresql-row-level-security.md).
- Knowledge documents and model artifacts use local filesystem paths. Tenant path handling and permissions are present, but this does not supply shared storage, encrypted object storage, backup, or disaster recovery.

## Verification evidence and limits

- The final 187-test suite passed against disposable PostgreSQL 17. Security regression cases cover representative same-tenant and cross-tenant request, decision, approval, workflow, and model access.
- We did not run the full two-tenant end-to-end business acceptance matrix, test every table through direct SQL, or verify production database roles, RLS, backups, or storage controls.
- The production container was started with the disposable test database only. `/health`, `/health/ready`, and `/dashboard/` returned HTTP 200. No customer or persistent development database was used.

## Release gate

Application-level tenant checks are materially stronger after this change, but RLS and a complete adversarial cross-tenant acceptance run remain required before a limited pilot or production deployment.
