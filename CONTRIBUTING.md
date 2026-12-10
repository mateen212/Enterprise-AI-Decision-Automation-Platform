# Contributing

This repository is a modular monolith. Keep changes within the existing FastAPI, PostgreSQL, and static-dashboard design unless an architecture decision is reviewed separately.

## Add or change a feature

1. Find the owning domain under `backend/app/` and keep business rules in its service layer; routes should handle HTTP input/output and dependencies.
2. Add or update Pydantic/API contracts where the external interface changes. Preserve existing API behavior unless an intentional contract change is documented.
3. Add focused tests under `backend/app/tests/` using descriptive `test_<behavior>.py` names. Use synthetic data and tenant-separated fixtures for authorization-sensitive behavior.
4. For PostgreSQL behavior, use only the dedicated disposable `m3_test` database required by the test fixtures. Never point tests or migration rehearsal at a persistent development, staging, or production database.
5. If schema changes are required, add a forward Alembic revision. Do not edit or rename historical migration files or revision IDs. Review tenant constraints, backfill behavior, and downgrade/restore implications.
6. Add an integration under `backend/app/integrations/` only when a real provider contract and authorization/idempotency requirements are defined. The purchase-order adapter remains mock-only.
7. Update the relevant API, module, architecture, security, or release documentation. Follow `docs/FILE_NAMING_STANDARD.md` and `docs/REPOSITORY_STRUCTURE.md`.

## Validate before review

From the repository root, use the pinned environment and a disposable PostgreSQL service:

```sh
node --check frontend/app.js
python -m alembic upgrade head
python -m pytest -q -p no:cacheprovider backend/app/tests
git diff --check
```

The database commands above are safe only when `DATABASE_URL` points to a disposable database. Do not run migrations against the persistent local Compose database as part of tests. Build checks use `docker build --platform linux/amd64 -f backend/Dockerfile.production .`; validate production Compose with required synthetic/local settings.

## Pull requests

Describe behavior and security impact, list migrations and compatibility risks, include exact test commands/results, and identify configuration or deployment changes. Do not commit secrets, local caches, customer data, model caches, or unreviewed generated artifacts. CI checks are required before merge; repository administrators own branch protection settings.
