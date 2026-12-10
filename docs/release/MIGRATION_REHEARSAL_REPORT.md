# Migration Rehearsal Report

**Rehearsal date:** 2026-12-11  
**Database target:** disposable PostgreSQL 17 / pgvector containers only.

## Evidence

1. A fresh empty disposable database upgraded from base to `f11a10d4f221` successfully.
2. A second disposable database upgraded to `b8d42e1c4f90`. Synthetic records were inserted for two tenants: users, purchase requests, import fingerprints, attachment metadata, and knowledge-document metadata.
3. The same database upgraded from `b8d42e1c4f90` through every revision to `f11a10d4f221`. Both request rows remained, both import fingerprints remained, both derived import identity keys were populated, and both attachments and knowledge metadata rows remained.
4. The full regression suite, including PostgreSQL integration tests, passed after these rehearsals.

## Chain and limitations

The chain is linear from `0c386b75639d` through the no-op `7f4c2a9d1e20` bridge, `a31f7c4d9e62`, `b8d42e1c4f90`, `c9d14e6a8b30`, and the subsequent Module 4–11 revisions through `f11a10d4f221`. The latest security/payload revisions include `9c4b2a1f7e60`, `a73e91c5d042`, and `d5b4e0a7c91f`.

The rehearsal verifies migration execution and preservation for the synthetic records listed above. It does not include legacy decisions, approvals, predictions, or automation actions at `b8d42e1c4f90` because those Module 7–9 tables are introduced later in the chain. It also does not establish that a particular existing database's physical schema exactly matches the schema expected at `b8d42e1c4f90`; the historical Module 2 bridge has no original migration body. No persistent development, staging, or production DB was read or changed.

The later platform-administration migration rehearsal used a restored populated local backup and reached the administration migration chain; it retained the five tenant rows and populated the new tenant slug/time-zone/locale fields. That result is summarized in `../architecture/ADMINISTRATION_ARCHITECTURE.md`. The persistent local database was independently advanced to `d2471c9e83aa`. This is local rehearsal evidence only and does not guarantee compatibility with an arbitrary database or substitute for a sanitized production snapshot rehearsal.

Several authorization/evidence migrations are intentionally forward-only. A rollback plan requires a verified backup and restore rehearsal, not `downgrade`.

## Deployment gate

Before a real upgrade, compare the target's schema and Alembic version with the expected baseline, obtain a verified backup, inventory legacy authority rows, rehearse against a sanitized schema-and-data clone, measure locks/duration, verify row counts and constraints, and document restore steps. Do not infer safety for an uninspected existing database from this synthetic rehearsal.
