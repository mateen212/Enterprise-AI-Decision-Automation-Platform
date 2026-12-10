# Backup and Recovery Runbook

## Current local baseline

The local Compose database is PostgreSQL 17 with pgvector. The previous local backup artifact is outside Git at `/Users/dev/Library/Application Support/enterprise-ai-platform-backups/enterprise_ai-20261211.dump`; see `DATABASE_BACKUP_AND_RESET_REPORT.md` for source identity, checksum, and restore rehearsal. Protect this file as sensitive business data and retain the globals export in the same protected directory.

Example local dump (target identity must be checked before use):

```sh
docker exec enterprise-ai-db pg_dump -U platform -d enterprise_ai -Fc > enterprise_ai.dump
shasum -a 256 enterprise_ai.dump
pg_restore --list enterprise_ai.dump
```

Restore only into a newly created isolated database, then compare migration revision, schema/table counts, and record aggregates before accepting it. Never restore over a running persistent database as a rehearsal.

## Required production design (not deployed)

- RDS automated backups and point-in-time recovery; encrypt snapshots and backup storage with KMS.
- Set business-approved recovery point and recovery time objectives before sizing retention.
- Periodically restore a snapshot/PITR point into a private isolated recovery environment and run schema, data, application, and tenant-isolation checks.
- Uploaded documents currently live on a local filesystem volume, not in PostgreSQL. A database backup alone does not restore them. Move uploads to a versioned, encrypted private S3 bucket or define and rehearse consistent volume backups before production.
- Model artifacts and embedding caches are currently local; classify model artifacts as required/reproducible and separately back up promoted artifacts with integrity metadata. Caches can be rebuilt only after source/model availability is confirmed.
- Record checksums and restore provenance, restrict backup access, and do not store backups in Git.

## Recovery sequence

1. Declare incident and identify recovery point and tenant/data scope.
2. Prevent conflicting writes; preserve logs and snapshots.
3. Restore RDS and object/document data to isolated resources.
4. Verify Alembic revision and execute forward-only migrations if specifically approved.
5. Compare database/document manifests and checksums; validate encryption and access policies.
6. Run readiness and two-tenant authorization tests before traffic cutover.
7. Record elapsed recovery, data loss window, anomalies, and approval in the incident record.

RPO/RTO, retention periods, and a tested AWS restore are not yet defined or proven.
