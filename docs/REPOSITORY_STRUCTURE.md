# Repository Structure

This document describes the checked-in implementation, not a target architecture. The project is a modular monolith: one FastAPI application, a PostgreSQL database, and a same-origin static dashboard.

## Top level

- `backend/`: Python application, tests, Alembic migrations, requirements, and API container definitions.
- `data/`: tracked sample CSV and `.gitkeep` markers for local data locations. Do not put customer data here.
- `docs/`: API/data contracts, architecture, decisions, module guides, workflow descriptions, reviews, audits, and release evidence.
- `frontend/`: static HTML and JavaScript served by the API.
- `infra/`: README-only reserved area. Active Compose and Docker configurations currently live at the repository root and in `backend/`.
- `models/`: model conventions and an ignored local `artifacts/` area for classifier files and Hugging Face cache. These local artifacts are not tracked source files.
- `scripts/`: README-only reserved area; no executable maintenance scripts currently exist.
- `.github/workflows/`: GitHub Actions CI.

## Backend layout

- `backend/app/main.py`: creates the FastAPI app and registers routers/middleware.
- `backend/app/api/routes/`: HTTP endpoints for identity, requests, ingestion, integrations, knowledge, ML, analysis, workflows, decisions, automation, audit, monitoring, dashboard, and health.
- `backend/app/core/`: typed settings and JWT secret-generation utility.
- `backend/app/identity/`: authentication, identity schemas/services, dependencies, and authorization helpers.
- `backend/app/requests/`, `tenants/`, `approvals/`, `agents/`, and `common/`: currently README-only reserved packages (plus `__init__.py` where present). They are not separate implemented service layers; current request, approval, and tenant behavior resides in routes and domain services described below.
- `backend/app/data_ingestion/`: CSV/import lifecycle and ETL services.
- `backend/app/db/` and `backend/app/database.py`: SQLAlchemy base/session and tenant repository.
- `backend/app/models/`: SQLAlchemy entities.
- `backend/app/knowledge/`: document retrieval and local file storage.
- `backend/app/ml/`: prediction and controlled model improvement.
- `backend/app/llm/`: LLM provider boundary and structured analysis service.
- `backend/app/workflows/`: persisted purchase-request state machine.
- `backend/app/decisions/`: deterministic decision, approval, payload-binding, and policy services.
- `backend/app/automation/`: mock purchase-order action and reconciliation service.
- `backend/app/integrations/`: PostgreSQL source connector.
- `backend/app/audit/` and `monitoring/`: append-oriented audit support and in-process metrics.
- `backend/app/tests/`: all executable unit, API, and PostgreSQL-backed tests.

## Database and deployment

- `backend/migrations/versions/`: historical Alembic revisions. Revision IDs, filenames, ordering, and parent references are compatibility-critical; do not rename or rewrite them.
- `alembic.ini`: repository Alembic entry point.
- `docker-compose.yml`: local development services, including persistent PostgreSQL volume configuration.
- `docker-compose.production.yml`: API-only controlled runtime configuration with external database settings.
- `backend/Dockerfile`: development API image (reload enabled).
- `backend/Dockerfile.production`: pinned, non-root runtime image.
- `backend/requirements.txt`: broad development dependency constraints; lock files provide pinned environments.

## Documentation

- `docs/architecture/`: intended architecture and deployment proposal.
- `docs/decisions/`: architecture decision records.
- `docs/modules/`: focused implementation guides with descriptive names.
- `docs/workflows/`: workflow specifications, including categories not yet implemented.
- `docs/reviews/`, `docs/audits/`, and `docs/release/`: dated or scoped evidence. Preserve historical results and distinguish them from current implementation claims.
- `docs/PROJECT_STRUCTURE.md`: legacy pointer to this document.

## Tests and data

Tests are named by behavior/domain in `backend/app/tests/`. `pytest.ini` points discovery to that directory. `data/sample/purchase_requests.csv` is a safe example input; `data/synthetic/` currently contains guidance only. `data/raw/`, `processed/`, and `uploads/` contain tracked placeholders, not a bundled customer dataset.
