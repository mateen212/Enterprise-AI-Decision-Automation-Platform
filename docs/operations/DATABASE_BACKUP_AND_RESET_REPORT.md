# Database Backup and Reset Report

## Source identity

- Docker Compose project/service: `enterprise-ai-platform` / `db`.
- Container: `enterprise-ai-db`, image `pgvector/pgvector:pg17`.
- Database: `enterprise_ai`; owner/application role: `platform`.
- Persistent volume: `enterprise-ai-platform_postgres_data`, mounted at `/var/lib/postgresql/data`.
- Source Alembic revision: `b8d42e1c4f90`.
- Source schema: 23 public base tables.
- Database port is loopback-bound at `127.0.0.1:5432`.

The reset scope is the database `enterprise_ai` only. It does not include dropping/recreating the container, PostgreSQL server, volume, or any other database or Docker resource.

## Backup evidence

- Created: 2026-12-11 (local time, Asia/Karachi).
- Database archive: `/Users/dev/Library/Application Support/enterprise-ai-platform-backups/enterprise_ai-20261211.dump` (PostgreSQL custom format, schema and data).
- Archive SHA-256: `f6d2af1cffc19646eb36d8b01bbd685ea664b0cbdb6347a7c106750300c0803f`.
- PostgreSQL globals export: `/Users/dev/Library/Application Support/enterprise-ai-platform-backups/postgres-globals-20261211.sql`.
- Globals export SHA-256: `103fd9da1e70ee107759531b8dac983705259051c9d6f76b70b04b79c8f5707b`.
- Backup directory mode: 700; files mode: 600. Both files are outside the repository. Globals contents were not printed or inspected.
- `pg_restore --list` archive validation: passed.

## Restore rehearsal

The custom archive was restored with owner remapping into a separate disposable PostgreSQL 17/pgvector database backed by temporary storage. The restored database reported revision `b8d42e1c4f90`, 23 public base tables, 5 tenants, 5 users, 1 integration, and 1 role, matching the source aggregates. The queried request/workflow/decision/approval/automation/policy/document/vector/prediction/audit records totalled zero in both source and restore. This verifies the database archive restore; it does not verify restoration of filesystem documents or model artifacts.

## Reset authorization and expected loss

The user subsequently instructed the agent to complete all checkpoints without further approval pauses. This was treated as authorization for the exact reset scope specified above, after backup and restore verification. The reset discards the active database's current 5 tenant rows, 5 user rows, 1 integration row, and 1 role row; those records remain recoverable from the verified backup. The queried business lifecycle tables were empty. No other database or Docker resource is in scope.

## Reset and post-reset verification

The database `enterprise_ai` was recreated in the existing `enterprise-ai-db` container. The PostgreSQL server, container, `enterprise-ai-platform_postgres_data` volume, other databases, and unrelated Docker resources were retained. The existing API container was briefly stopped to release database connections and restarted before migrations.

`python -m alembic upgrade head` executed inside the existing API container using its configured database connection and completed with exit 0. The persistent database initially reached `f11a10d4f221` and was later advanced additively for Checkpoints G–H to `d2471c9e83aa`; the current schema has the `vector` extension (version 1.0.0). Aggregate checks show zero tenants and users after reset. `/health/ready` returned ready with the database connected. The temporary-storage restore rehearsal containers remain separate and are not the persistent database.
