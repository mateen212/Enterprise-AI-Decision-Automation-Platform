# Enterprise AI Decision & Automation Platform

A multi-tenant decision-support platform for controlled business workflows. The shared intake accepts customer complaints, purchase requests, financial transactions, employee requests, vendor invoices, and operational issues. Purchase requests are the only category with a governed workflow today. Deterministic policy rules make business decisions; machine learning and retrieval-grounded LLM analysis provide evidence and recommendations.

## Current scope

The repository contains a FastAPI modular monolith with tenant-scoped intake for six request categories, ingestion, knowledge retrieval, ML prediction, LLM analysis, explicit purchase workflow orchestration, policy decisions and human approvals, mock purchase-order automation, audit/metrics, governed model improvement, and a static dashboard. The five non-purchase categories are currently intake-only; category-specific evidence, policies, decisions, approvals, and actions have not been implemented for them. Purchase-request lifecycle calls are staged across separate API endpoints. The purchase-order adapter is mock-only; no live ERP or finance action is connected.

## Architecture and technology

- Python 3.13, FastAPI, Pydantic, SQLAlchemy, Alembic
- PostgreSQL with pgvector
- scikit-learn for the controlled purchase-risk model
- Sentence Transformers for local embeddings
- Configurable Ollama boundary for LLM analysis
- Optional Boto3 S3 storage adapter for tenant-prefixed knowledge documents; on ECS, use task-role credentials
- Static HTML and JavaScript dashboard served by FastAPI
- Docker Compose for local development

The implementation uses persisted state-machine workflow orchestration and a static JavaScript dashboard. These differ from the original blueprint's contemplated LangGraph orchestration and Streamlit dashboard. See `docs/architecture/04_SYSTEM_ARCHITECTURE.md` and the ADRs for design context.

## Request intake and purchase-request lifecycle

Submit a tenant-scoped request with `POST /api/v1/requests`. The API accepts all six canonical request categories with common `title` and `description` fields. Purchase requests additionally require amount and currency and can use the lifecycle below. Other categories are stored as `submitted` and are explicitly intake-only until their workflows are implemented.

1. Submit `POST /api/v1/requests`.
2. Run `POST /api/v1/workflows/purchase-requests/{request_id}`; validation, ML prediction, tenant-specific retrieval, and structured LLM analysis run and the request reaches `ready_for_decision`.
3. An independent tenant admin or decision evaluator calls `POST /api/v1/decisions/purchase/{request_id}`. Deterministic policy rules approve, reject, hold, or create a human approval task.
4. An authorized approver resolves required approval using `POST /api/v1/approvals/{approval_id}/resolve`.
5. A tenant admin invokes `POST /api/v1/automation/purchase-orders/{request_id}`. The mock action rechecks authority, payload binding, evidence, and idempotency.
6. Review request history at `/api/v1/audit/requests/{request_id}/timeline` when authorized.

The stages are separate API calls, not one cross-provider transaction. See `docs/API_CONTRACTS.md` and the module guides for endpoint details.

## Repository map

- `backend/app/` — API routes, identity, services, and models
- `backend/app/tests/` — unit, API, PostgreSQL integration, security, and regression tests
- `backend/migrations/` — ordered Alembic migrations
- `frontend/` — static dashboard
- `docs/architecture/`, `docs/decisions/`, `docs/modules/` — architecture, ADRs, and module guides
- `docs/release/` — release-hardening audit and verification reports
- `docs/REPOSITORY_STRUCTURE.md`, `docs/DEVELOPMENT_VS_PRODUCTION.md` — repository layout and runtime boundaries
- `docker-compose.yml` — local development services
- `backend/Dockerfile.production` and `docker-compose.production.yml` — hardened container configuration for controlled evaluation

## Local prerequisites

- Docker Engine and Docker Compose
- Git
- A local Ollama endpoint and model only if you want live local LLM analysis; the API reports provider unavailability when it is not available

## Safe local setup

1. Copy `.env.example` to `.env` and replace its placeholders with local-only values. Generate a 64-character hexadecimal JWT key with `python -m backend.app.core.jwt_secret` in the API container. Do not commit `.env` or use development values in shared environments.
2. Start the development services with `docker compose up --build -d`.
3. Apply the schema to the local development database with `docker compose exec api python -m alembic upgrade head`.
4. Check API readiness at `http://localhost:8000/health/ready`.

Compose does not automatically reset or migrate the database. Never use a persistent development database as a test or migration rehearsal target.

## Tests and migration commands

CI runs `python -m alembic upgrade head` and `python -m pytest -q -p no:cacheprovider backend/app/tests` against a disposable PostgreSQL 17 pgvector service. JavaScript is checked with `node --check frontend/app.js`; CI also builds the production Docker image and validates the production Compose configuration. For local database-backed tests, provide a separate disposable database whose host begins `m3-postgres-test-` and whose database name is `m3_test`; the PostgreSQL test fixtures refuse other targets. The production image installs pinned versions from `backend/requirements-production.lock`; `backend/requirements.lock` also includes test dependencies. Version pins improve repeatability but do not yet include artifact hashes, and the production image currently targets Linux amd64.

Inspect the migration graph with `python -m alembic history`. Apply migrations only to the intended database after verifying `DATABASE_URL`.

## API and dashboard

- OpenAPI: `http://localhost:8000/docs`
- Dashboard: `http://localhost:8000/dashboard/`
- Liveness: `http://localhost:8000/health`
- Readiness (includes database connectivity): `http://localhost:8000/health/ready`

Tenant registration is disabled by default. No default website credentials are included; create accounts only through the configured identity flow.

## Known limitations and security boundaries

- PostgreSQL RLS is not implemented; tenant access is enforced by authenticated server-side identity, application predicates, tenant-aware constraints, and object-level checks. See ADR-009.
- The purchase-order action is mock-only. Uncertain outcomes cannot be safely reconciled against a real provider without provider-side idempotency and status lookup.
- Documents and model artifacts use local filesystem paths. Production-grade shared object storage, backup, retention, and disaster recovery are not implemented.
- Audit records are append-only for application users and protected by a database trigger, but a sufficiently privileged database operator can alter the database.
- Metrics are in-process. Centralized monitoring, alerting, queues, high availability, and production recovery objectives are not implemented.
- AWS infrastructure is proposed in `docs/architecture/06_AWS_DEPLOYMENT_ARCHITECTURE.md`; it has not been deployed.

## License

No license is declared in this repository. Do not assume that public visibility grants permission to reuse or redistribute it.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md), [repository structure](docs/REPOSITORY_STRUCTURE.md), and [file naming standard](docs/FILE_NAMING_STANDARD.md) before adding or moving files.
