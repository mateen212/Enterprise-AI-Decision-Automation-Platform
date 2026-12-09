# Project Folder and File Structure

## Full directory map

```text
enterprise-ai-platform/
├── README.md
├── pyproject.toml
├── .env.example
├── .gitignore
├── docker-compose.yml
├── docs/
│   ├── MASTER_BLUEPRINT.md
│   ├── ARCHITECTURE.md
│   ├── DATABASE_ERD.md
│   ├── API_CONTRACTS.md
│   ├── SECURITY_AND_TENANCY.md
│   ├── DATA_DICTIONARY.md
│   ├── DEVELOPMENT_GUIDE.md
│   ├── decisions/
│   └── workflows/ (six workflow specifications)
├── backend/
│   ├── app/
│   │   ├── main.py
│   │   ├── core/ (configuration and shared runtime setup)
│   │   ├── api/ tenants/ identity/ requests/
│   │   ├── data_ingestion/ knowledge/ ml/ llm/ agents/
│   │   ├── workflows/ decisions/ approvals/ integrations/
│   │   ├── audit/ monitoring/ common/
│   ├── migrations/
│   └── tests/
├── frontend/
├── data/
│   ├── sample/ synthetic/ raw/ processed/ uploads/
├── models/
│   └── artifacts/
├── scripts/
├── infra/
│   ├── docker/
│   └── compose/
└── .github/workflows/
```

## Responsibility of every area

- `backend/app/api/`: HTTP routers, API versioning, request/response contracts, and dependency wiring.
- `backend/app/tenants/`: Tenant lifecycle, tenant context, tenant-scoped access helpers. Never trust tenant_id from an unverified request body.
- `backend/app/identity/`: Authentication, users, password hashing, sessions/tokens, and role-based authorization.
- `backend/app/requests/`: Shared business-request lifecycle and category-specific validation for all six request types.
- `backend/app/data_ingestion/`: CSV, Excel, JSON, PDF and later API/database ingestion; mapping, validation, normalization, deduplication, import reports.
- `backend/app/knowledge/`: Tenant-isolated policy/document ingestion, parsing, chunking, embeddings, vector search, and source references.
- `backend/app/ml/`: Task-specific model loading, inference, feature preparation, evaluation, and model version metadata. No retraining per request.
- `backend/app/llm/`: Provider adapters, prompts, structured output validation, retries, quotas, and provider-failure handling.
- `backend/app/agents/`: Constrained agents and allow-listed tools. Agents cannot bypass deterministic authorization or approval gates.
- `backend/app/workflows/`: Workflow orchestration and state machines, starting with purchase requests.
- `backend/app/decisions/`: Deterministic policy evaluation, thresholds, permissions, decision records, and rule versioning.
- `backend/app/approvals/`: Human approval tasks, approver eligibility, approval/rejection comments, and escalation.
- `backend/app/integrations/`: External ERP/CRM/HR/finance/ticketing adapters, secret references, and idempotent execution.
- `backend/app/audit/`: Append-oriented audit events, correlation IDs, actor attribution, and action history.
- `backend/app/monitoring/`: Structured logs, metrics, tracing hooks, health/readiness checks, and operational alerts.
- `backend/app/common/`: Small cross-domain primitives only: shared exceptions, pagination, identifiers, time utilities.

- `backend/app/main.py`: creates the FastAPI application and registers routers/middleware as they are implemented.
- `backend/app/core/config.py`: typed environment-based settings; no secrets hard-coded in source.
- `backend/migrations/`: Alembic migration history; reproducible database schema changes.
- `backend/tests/`: unit, API, database, tenant isolation, authorization, workflow and failure tests.
- `docs/`: architecture, ERD, API contracts, security, data dictionary, ADRs and workflow specifications.
- `data/sample/` and `data/synthetic/`: safe sample/fake data for tests and demos.
- `data/raw/`, `processed/`, `uploads/`: local runtime data; excluded from Git.
- `models/artifacts/`: local model binaries; excluded from Git.
- `scripts/`: repeatable developer and maintenance commands.
- `infra/`: deployment configuration, added only when needed.
- `frontend/`: dashboard/UI, introduced after backend contracts stabilize.
- `.github/workflows/`: future automated lint/test/build checks.

## Recommended file pattern inside a domain

```text
requests/
├── models.py       # SQLAlchemy database tables
├── schemas.py      # Pydantic input/output contracts
├── repository.py   # Tenant-scoped database reads/writes
├── service.py      # Business use cases
├── router.py       # HTTP endpoints; calls services
└── tests/          # Domain-specific tests
```

Not every domain needs every file immediately. Add a file when there is real behavior to implement, not just to make the tree look complete.

## Root files

- `README.md`: project overview and local setup.
- `pyproject.toml`: Python version, dependencies, packaging, pytest and lint configuration.
- `.env.example`: safe environment variable template. Copy to `.env`; never commit `.env`.
- `.gitignore`: excludes virtual environments, secrets, caches, local data and model artifacts.
- `docker-compose.yml`: local PostgreSQL + pgvector service and persistent volume.

## Backend starter files

- `main.py`: FastAPI application and health endpoint.
- `core/config.py`: loads typed settings from `.env` and environment variables.
- `tests/test_health.py`: verifies that the API imports and the health endpoint returns HTTP 200.
- `migrations/`: will contain Alembic configuration and versioned schema changes.

## How a request travels through the platform

Authenticate user -> derive tenant from authenticated identity -> validate request -> persist request -> fetch tenant-scoped data -> optional ML inference and policy retrieval -> structured LLM analysis if useful -> workflow orchestration -> deterministic decision -> human approval if required -> authorized idempotent integration action -> audit.

The LLM/agent is not the final authority for sensitive actions. New requests do not retrain models. Policy changes update the knowledge index. Model changes follow a separate evaluated and approved lifecycle.

## Six workflow specifications

- `purchase_request.md`: purchasing data, budget/vendor checks, purchasing policy, approval matrix and mock PO action.
- `customer_complaint.md`: customer/product/order details, severity, service policy, response draft and escalation.
- `financial_transaction.md`: transaction event, anomaly signals, financial controls, review routing and strict authorization.
- `employee_request.md`: employee, request category, HR policy, manager/role checks and approval.
- `vendor_invoice.md`: extraction, duplicate checks, PO matching, AP policy and payment approval handoff.
- `operational_issue.md`: issue/asset, severity, SOP retrieval, incident correlation and permitted remediation.

## Test requirements

Test cross-tenant denial, tenant-isolated vector retrieval, invalid inputs, malformed LLM output, provider outage, approval permissions, blocked unapproved actions, idempotent retries, and complete audit traceability.

## Development order

1. Python environment, FastAPI, PostgreSQL and migrations.
2. Tenant and identity foundation.
3. Common request intake for six categories.
4. File ingestion, then API/database connectors.
5. Tenant-specific knowledge retrieval.
6. One measurable ML baseline.
7. LLM provider adapter and structured outputs.
8. Purchase workflow.
9. Deterministic decision and human approval.
10. Mock automation, audit, then expand to other workflows.

Do not add Kubernetes, six independent agents, real payment execution, or heavyweight infrastructure at the foundation stage.
