# Local Development Runbook

## Start the application

1. Install the repository's pinned backend dependencies using the documented project setup. Do not commit local credentials.
2. Copy `.env.example` to a local-only environment file and fill required values locally. Never paste secret values into issues, logs, screenshots, or source control.
3. Start PostgreSQL/pgvector and the API with `docker compose up -d db api`.
4. Apply migrations only to the intended local development database with `docker compose exec api python -m alembic upgrade head` after checking the selected Compose project and database identity.
5. Open `http://127.0.0.1:8000/dashboard/`. Platform provisioning requires a separately configured one-time `PLATFORM_BOOTSTRAP_TOKEN`; no default platform account is provided.

## Checks

Run backend tests only against a confirmed disposable PostgreSQL database. The repository suite command is:

```sh
python -m pytest -q -p no:cacheprovider backend/app/tests
```

The command alone does not make a database disposable. Set `DATABASE_URL` and `M3_TEST_DATABASE_URL` to an isolated test service, not the persistent Compose database. Validate frontend syntax with `node --check frontend/app.js` and `node --check frontend/platform.js`; validate Compose with `docker compose config -q`.

## Data and safety

- Persistent local DB identity and backup evidence are recorded in `DATABASE_BACKUP_AND_RESET_REPORT.md`.
- Do not reset volumes or databases as part of routine setup. Use a new disposable test database for migration/test rehearsals.
- Uploads and model artifacts use local storage in the current implementation. Treat them as persistent data and back them up separately if they matter.
- Purchase-order execution is a mock action. No live ERP or procurement provider is configured.
