# Enterprise AI Decision & Automation Platform

A multi-tenant decision-support platform for controlled business workflows. It has tenant-scoped intake and manually staged policy and review lifecycles for customer complaints, purchase requests, financial transactions, employee requests, vendor invoices, and operational issues. The purchase-request path additionally combines a conventional ML risk prediction, tenant-scoped knowledge retrieval, and structured LLM analysis as advisory evidence. Deterministic policy rules and authorized humans remain the decision authority.

## Current scope

The repository contains a FastAPI modular monolith with tenant-scoped intake, CSV/database ingestion, knowledge retrieval, a purchase-risk model, LLM analysis, policy evaluation and review flows for six request categories, audit/metrics, governed model improvement, and a static dashboard. Complaints, financial transactions, employee requests, vendor invoices, and operational issues use category-specific deterministic processing and policies. Their process/review/resolve or mock-execution stages are separate API calls. Purchase requests also run a bounded evidence workflow before the separate decision, approval, and mock purchase-order steps. There is no single end-to-end background orchestrator. All external business-system effects are absent or represented by mocks; no ERP, payment, HR, AP, customer-support, or incident-management provider is connected.

## Architecture and technology

- Python 3.13, FastAPI, Pydantic, SQLAlchemy, Alembic
- PostgreSQL with pgvector
- scikit-learn for the controlled purchase-risk model
- Sentence Transformers for local embeddings
- Ollama and AWS Bedrock provider adapters for structured LLM analysis; live provider availability is configuration-dependent and has not been established by this repository snapshot
- Optional Boto3 S3 storage adapter for tenant-prefixed knowledge documents; on ECS, use task-role credentials
- Static HTML and JavaScript dashboard served by FastAPI
- Docker Compose for local development

The implementation uses a persisted, bounded Python state machine for the purchase evidence workflow and explicit API/service steps for the other workflows. It does not include LangGraph, Airflow, a background queue, or autonomous agent execution. The static JavaScript dashboard differs from the original blueprint's contemplated Streamlit dashboard. See `docs/architecture/04_SYSTEM_ARCHITECTURE.md` and the ADRs for design context.

## Request intake and purchase-request lifecycle

Submit a tenant-scoped request with `POST /api/v1/requests`. The API accepts all six canonical request categories and validates category-specific fields. Purchase requests additionally require amount and currency and can use the evidence and decision lifecycle below. The other five categories have their own deterministic processing and policy APIs. Complaint resolution is internal; financial and domain-workflow mock executions are manually invoked after their review stages where policy allows. No workflow is automatically chained from intake.

1. Submit `POST /api/v1/requests`.
2. Run `POST /api/v1/workflows/purchase-requests/{request_id}`; validation, ML prediction, tenant-specific retrieval, and structured LLM analysis run and the request reaches `ready_for_decision`.
3. An independent tenant admin or decision evaluator calls `POST /api/v1/decisions/purchase/{request_id}`. Deterministic policy rules approve, reject, hold, or create a human approval task.
4. An authorized approver resolves required approval using `POST /api/v1/approvals/{approval_id}/resolve`.
5. A tenant admin invokes `POST /api/v1/automation/purchase-orders/{request_id}`. The mock action rechecks authority, payload binding, evidence, and idempotency.
6. Review request history at `/api/v1/audit/requests/{request_id}/timeline` when authorized.

The stages are separate API calls, not one cross-provider transaction. The other workflow entry points are `POST /api/v1/complaints/{request_id}/process|review|resolve`, `POST /api/v1/financial-transactions/{request_id}/process|review|execute-mock`, and `POST /api/v1/domain-workflows/{request_type}/{request_id}/process|review|execute-mock` for employee requests, vendor invoices, and operational issues. Vendor invoices also support a request-information step. These actions are deterministic and tenant-scoped; configured policy does not grant a user new permissions. See `docs/architecture/04_SYSTEM_ARCHITECTURE.md`, `docs/architecture/03_AI_ML_ARCHITECTURE.md`, and `docs/API_CONTRACTS.md` for the detailed boundaries.

The purchase-risk model is the only trained classifier. It is a scikit-learn `DictVectorizer` plus `LogisticRegression` model with six structured features; its present synthetic/demo evidence does not establish real-world business accuracy. Other workflows use deterministic category rules, not trained ML predictions. RAG uses local Sentence Transformers embeddings and tenant-filtered pgvector; the configured embedding model must be available locally. The LLM adapters validate structured analysis and citations, but model output is advisory and no live Ollama or Bedrock inference is claimed here.

## Repository map

- `backend/app/` — API routes, identity, services, and models
- `backend/app/tests/` — unit, API, PostgreSQL integration, security, and regression tests
- `backend/migrations/` — ordered Alembic migrations
- `frontend/` — static dashboard
- `docs/architecture/`, `docs/decisions/`, `docs/learning/` — architecture, ADRs, and learning guides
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
- Local development can store documents and model artifacts on the filesystem; S3 adapters and Terraform support are present, but AWS storage has not been runtime-verified. Backup/restore, retention, and disaster recovery still need operational validation.
- Audit records are append-only for application users and protected by a database trigger, but a sufficiently privileged database operator can alter the database.
- Metrics are in-process. Centralized monitoring, alerting, queues, high availability, and production recovery objectives are not implemented.
- AWS Terraform is present under `infra/terraform/` and provider-backed validation is documented, but no AWS resources have been planned against an account or deployed. Read [`docs/architecture/AWS_DEPLOYMENT_ARCHITECTURE.md`](docs/architecture/AWS_DEPLOYMENT_ARCHITECTURE.md) and [`docs/deployment/AWS_DEPLOYMENT_GUIDE.md`](docs/deployment/AWS_DEPLOYMENT_GUIDE.md) before an operator-led demonstration deployment. The current cost estimate is a rough planning range, not a quote or spending cap; Bedrock inference is extra.
- PostgreSQL row-level security is absent. Tenant boundaries depend on application authorization, query scoping, tenant-aware constraints, and tests; do not describe this as database-enforced isolation.
- The current dashboard acceptance report records browser scenarios that remain incomplete. API/unit evidence and a working dashboard do not establish complete browser acceptance for all six workflows.
- The purchase model's thresholds and evaluation gates are engineering safeguards, not business-approved quality criteria. There is no automated training, fairness assessment, feature-drift alert, or automatic rollback controller.

## License

No license is declared in this repository. Do not assume that public visibility grants permission to reuse or redistribute it.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md), [repository structure](docs/REPOSITORY_STRUCTURE.md), and [file naming standard](docs/FILE_NAMING_STANDARD.md) before adding or moving files.
