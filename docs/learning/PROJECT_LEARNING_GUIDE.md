# Enterprise AI Platform — Project Learning Guide

**Purpose:** explain the platform in approachable terms for a project presentation and guide a developer through the code. This document describes the current implementation and the evidence from the isolated acceptance run dated 2026-12-12. A blueprint is intent; it is not proof that a capability is running.

## 1. The business problem

Companies receive requests from employees, customers, vendors, and internal systems. Those requests need to be checked against company rules, sometimes reviewed by a person, acted on safely, and recorded for later explanation.

The shared platform supports six request categories: purchase requests, customer complaints, financial transactions, employee requests, vendor invoices, and operational issues. Each tenant is an organization. The first user-facing slice is purchase requests. Other categories use the shared request and dashboard framework with their own validation and deterministic policy lifecycle.

The central safety rule is that a model or LLM can provide evidence or a recommendation, but it cannot grant a user permission or authorize a sensitive action. Policy evaluation, human review, and automation authorization are separate controls.

## 2. Data architecture

- **Relational source of truth:** PostgreSQL stores tenant, user and role information, requests, policies and versions, workflow/decision/review events, model metadata, and mock automation records. SQLAlchemy maps Python objects to the schema; Alembic describes forward schema changes.
- **Tenant ownership:** tenant-owned records carry a tenant identity and application services scope queries to the authenticated tenant. The application derives tenant context from the authenticated user. PostgreSQL Row-Level Security is not enabled, so database isolation currently relies on application checks and tests.
- **Flexible request details:** common request fields live in the shared business-request record; validated category-specific fields are placed in structured `category_details` within the request payload. Shared validation is used by request intake and CSV mapping.
- **Knowledge data:** uploaded document metadata and chunks are stored in PostgreSQL; vectors use pgvector. Local document bytes use tenant/document-scoped filesystem paths. An optional Boto3 storage adapter writes and deletes S3 objects, but its production AWS read path has not been implemented or verified.
- **Audit/history:** request events, decisions, approvals, automation actions, and audit records provide related but distinct histories. Mock execution records explicitly say they did not call a live provider.

Useful source files:

- `backend/app/models/entities.py` — SQLAlchemy entities and relationships.
- `backend/app/db/session.py` — database engine/session setup.
- `backend/migrations/versions/` — immutable Alembic history; do not rename or rewrite revision files.
- `backend/app/requests/validation.py` — category payload validation.
- `backend/app/data_ingestion/csv_etl.py` — CSV preview/import transformation.

## 3. AI and ML approach

Treat these as separate tools with limited jobs:

1. **Deterministic classification:** complaint and domain-workflow classifications use validated fields and explicit rules/keywords. That is not a trained ML prediction.
2. **Traditional ML:** the purchase-risk service loads a versioned scikit-learn model and records the model/prediction evidence. Candidate review and activation are separate governance actions. In this acceptance, a model trained from 40 synthetic examples was activated only in the isolated tenant; its synthetic score must not be interpreted as real-world accuracy.
3. **RAG:** the knowledge service embeds document chunks and uses tenant-scoped pgvector search. In the current isolated acceptance environment, complaint processing reported the local embedding model unavailable. No retrieval success is claimed for that complaint.
4. **LLM:** the provider adapter is intended to return structured advisory analysis. The dashboard reported local Ollama `qwen2.5:3b` unavailable (`local_provider_unreachable`). No LLM analysis was run in this acceptance.

If model weights are not cached, retrieval fails explicitly; it must not silently substitute fabricated evidence or download a model from the internet. The deterministic decision service remains authoritative when ML, RAG, or LLM output is absent or stale.

Relevant code: `backend/app/ml/service.py`, `backend/app/knowledge/service.py`, `backend/app/llm/service.py`, and `backend/app/decisions/`.

## 4. Current system architecture and lifecycle

The FastAPI application serves both JSON APIs and the static HTML/CSS/JavaScript dashboard. A typical purchase request follows:

```text
Browser → FastAPI authentication/tenant context → request validation/persistence
        → purchase workflow → ML / tenant knowledge / advisory analysis where available
        → ready_for_decision handoff → deterministic decision evaluation
        → separate human approval when required → independently authorized mock action
        → request events, audit history, and dashboard refresh
```

Purchase processing starts its staged workflow on submission. The other five categories use an explicit manual processing/triage action before policy review. They do not use an unverified background worker. The API route, domain service, policy engine, reviewer, and mock-execution endpoint remain separate so that each boundary can recheck authority.

Useful code paths include:

- Intake and workflow support labels: `backend/app/api/routes/requests.py`.
- Purchase orchestration: `backend/app/workflows/service.py` and `backend/app/api/routes/workflows.py`.
- Complaint policy/review/escalation: `backend/app/requests/complaints.py` and `backend/app/api/routes/complaints.py`.
- Financial lifecycle: `backend/app/requests/financial_transactions.py` and `backend/app/api/routes/financial_transactions.py`.
- Employee, invoice, and operational lifecycles: `backend/app/requests/domain_workflows.py` and `backend/app/api/routes/domain_workflows.py`.
- Purchase decision and approval: `backend/app/decisions/` and `backend/app/approvals/`.
- Shared dashboard: `frontend/index.html` and `frontend/app.js`.

Airflow is not part of this runtime. It may be installed on a developer machine, but the application does not invoke it. The implemented purchase workflow is a bounded Python service; complaint and other domain processing are user-triggered API calls. A scheduler should be introduced only for a demonstrated recurring/background requirement and with an explicit operational design.

## 5. Technology choices and alternatives

| Need | Current choice | Why it fits this phase | Alternative and trade-off |
|---|---|---|---|
| API | FastAPI / Python | Existing application, typed request handling, and Python AI ecosystem | A different web framework would add migration work without closing a current gap. |
| Main data | PostgreSQL + SQLAlchemy + Alembic | Transactions, relational constraints, JSONB payloads, and migration lineage | Separate stores per workflow increase operational overhead; RLS is a future defense in depth. |
| Vector search | pgvector | Keeps tenant knowledge close to relational data for the initial scale | A managed vector service may scale independently but adds another service and tenant-boundary configuration. |
| Frontend | Static same-origin HTML/JS | Reuses the existing dashboard and avoids a separately hosted frontend | Vue/React/Streamlit could improve larger UI work but require build/deployment changes. |
| Decision authority | Deterministic Python rules plus independent human review | Explainable and testable permission boundary | LLM-only decisions are unsafe for sensitive outcomes. |
| Workflow coordination | Explicit service/state transitions | Fits current staged process and is testable | LangGraph or Airflow can help complex graphs or scheduled pipelines, but neither is currently the running orchestrator. |
| Automation | Persisted mock action with idempotency | Demonstrates authorization and duplicate protection without real external effects | Real ERP/HR/payment connectors need their own credentials, contracts, sandbox tests, and incident controls. |

## 6. AWS deployment preparation and SDK usage

There is no AWS deployment in this repository state and no Terraform infrastructure yet. A reasonable candidate topology is:

- **ECS Fargate** to run the containerized API without managing hosts.
- **RDS for PostgreSQL** as the relational source of truth; confirm pgvector version availability for the selected PostgreSQL minor version and region before choosing it.
- **Private S3** for durable uploaded documents after read/download, encryption, retention, and tenant-scoped key handling are complete.
- **ECR** for immutable container images.
- **Secrets Manager** for application/database secret references, with KMS-backed encryption and rotation design.
- **IAM task roles** to grant the application only the required object permissions using temporary role credentials.
- **Application Load Balancer + ACM** for HTTPS ingress; Route 53 only if the project has an approved domain.
- **CloudWatch** for structured logs, metrics, dashboards, alarms, and retention.
- **Bedrock** is only a possible future LLM provider. It is not integrated or tested here.

The code-level SDK adapter is `S3KnowledgeStorage` in `backend/app/knowledge/storage.py`; `boto3` is pinned in `backend/requirements.txt`. Application setup goes through `create_knowledge_storage(settings)`. The adapter currently implements object `put` and `delete`; do not assume it can download a document. It uses the SDK credential chain and should receive credentials from an ECS task role in cloud runtime—do not embed long-lived AWS access keys in `.env`, source code, task JSON, or browser storage.

Illustrative application use (not a command to upload data):

```python
storage = create_knowledge_storage(settings)
storage.put(tenant_id, document_id, document_bytes)
```

Before enabling S3, finish and test authorized reads/downloads, an encrypted private bucket, public-access blocking, versioning and retention, least-privilege tenant-prefix IAM policies, and recovery. ML model artifacts still use local filesystem paths, so horizontally scaled tasks also need a durable artifact design.

Current preparation documents:

- `docs/architecture/AWS_DEPLOYMENT_ARCHITECTURE.md` — candidate topology and historical planning estimate.
- `docs/operations/AWS_DEPLOYMENT_RUNBOOK.md` — gated release, migration, and rollback sequence.
- `docs/release/AWS_DEPLOYMENT_REPORT.md` — status: not deployed.

AWS's supported pgvector versions change with engine releases; check the [RDS PostgreSQL extension matrix](https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-extensions.html). The ECS task role is the intended SDK identity mechanism; see [ECS task IAM roles](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-iam-roles.html). Rebuild a regional cost estimate with the AWS Pricing Calculator immediately before seeking spending approval; the existing estimate is only a historical screening estimate.

## 7. Monitoring, security, and cost controls

- **Authorization:** authenticated identity determines tenant. Owners may submit and process where allowed, but owner self-review is denied. A policy can set workflow outcomes and reviewer roles; it cannot grant the human user an RBAC role.
- **Fail closed:** missing policy/evidence, stale policy, missing model prediction, or unavailable provider must hold, reject, or require reprocessing/review according to the implemented workflow. It must not create a privileged action.
- **Idempotency:** mock actions are persisted with stable identity so replay does not create a second action. This is not proof of real-provider exactly-once behavior.
- **Audit:** successful decisions/reviews/actions and security denials are recorded. Cross-tenant denial should not reveal foreign business data.
- **Tenant isolation limitation:** current tests and services apply application-level tenant filters; RLS is absent. Production review must add adversarial tenant tests and decide whether to implement RLS with transaction-scoped context and connection-reuse tests.
- **Monitoring:** readiness reports database connectivity; request/workflow events and audit records provide application history. Production still needs centralized alerts, retention, alert ownership, and operational response drills.
- **Cost:** begin with one small API service, one database, and object storage; scale from measured workloads. Use tags, budgets/alerts, log retention, request/egress controls, and a current calculator estimate. Bedrock inference, multi-AZ database, load balancing, NAT, backups, and traffic transfer can dominate a small demonstration budget.

## 8. How to run and use the local project

The repository's [`README.md`](../../README.md) and [`LOCAL_DEVELOPMENT_RUNBOOK.md`](../operations/LOCAL_DEVELOPMENT_RUNBOOK.md) are the operator instructions. Their core flow is:

```sh
docker compose up --build -d
docker compose ps
curl -fsS http://localhost:8000/health/ready
```

Open the dashboard at `http://localhost:8000/dashboard/`. The health response confirms API/database readiness; it does not prove that LLM, embeddings, or external integrations work.

The repository documents this schema command for the intended local Compose database:

```sh
docker compose exec api python -m alembic upgrade head
```

It changes schema. Before using it, verify which Compose project/database is selected and take a backup when preserving local business data matters. Never point a test suite at the persistent development URL. PostgreSQL integration tests use `M3_TEST_DATABASE_URL` and intentionally refuse targets unless the database is named `m3_test` and its hostname starts with `m3-postgres-test-`.

Run tests only against an isolated database or the isolated in-memory test fixtures:

```sh
python -m pytest -q -p no:cacheprovider backend/app/tests
```

For AWS, use the deployment runbook after an owner has approved account, region, cost, IaC and security boundaries. This project was not deployed; the current continuation did not contact AWS.

## 9. Acceptance evidence and known limitations

The latest isolated suite run reported **235 passed, 41 skipped, 3 dependency deprecation warnings; exit code 0**. The PostgreSQL-specific pytest tests were skipped because no separate test URL was supplied. The isolated API acceptance environment itself used PostgreSQL and was at Alembic head `d2471c9e83aa`.

The dashboard submitted all six synthetic request types. The purchase UI completed an approved mock PO. Complaint and financial/employee/invoice/operational policy and review/action stages were executed through the isolated authenticated API and their resulting dashboard history was checked. The current LLM is unreachable and complaint embedding weights were missing. The local acceptance cannot prove RLS, real-world model quality, production uptime, real integrations, cloud restore, or browser prompt interactions that the test browser did not expose.

See [`BROWSER_BASED_FULL_PROJECT_ACCEPTANCE_REPORT.md`](../release/BROWSER_BASED_FULL_PROJECT_ACCEPTANCE_REPORT.md) for the detailed evidence, and [`COMPLAINT_WORKFLOW_TECHNICAL_HANDOVER.md`](../complaints/COMPLAINT_WORKFLOW_TECHNICAL_HANDOVER.md) for complaint architecture and instructor Q&A.

## 10. Five-minute project explanation and study order

**Short explanation:** “This is a multi-tenant FastAPI platform for six kinds of business requests. PostgreSQL stores tenants, request state, policies, decisions, approvals, and audit history; pgvector is used for tenant policy retrieval. Purchase requests use a staged workflow and a governed scikit-learn risk model when evidence is available. Other request types are manually triaged through deterministic tenant policies. Humans review sensitive outcomes, and current external actions are mock-only and idempotent. LLM output is advisory and currently unavailable in the local acceptance environment. The local demo has two synthetic tenants and role separation, but application filtering—not PostgreSQL RLS—enforces tenant isolation. AWS architecture and an S3 Boto3 adapter are prepared in part, but there is no IaC or AWS deployment. The latest suite had 235 passes and 41 PostgreSQL-specific skips, so production readiness is not claimed.”

Study source in this order:

1. `backend/app/api/routes/requests.py` — validated request creation and workflow handoff.
2. `backend/app/models/entities.py` — how state is persisted.
3. `backend/app/workflows/service.py` — purchase workflow transitions.
4. `backend/app/decisions/` and `backend/app/approvals/` — policy authority and human review.
5. `backend/app/requests/complaints.py`, `financial_transactions.py`, `domain_workflows.py` — domain-specific policy lifecycles.
6. `backend/app/automation/` — independent authorization and mock-action idempotency.
7. `backend/app/knowledge/service.py`, `backend/app/ml/service.py`, and `backend/app/llm/service.py` — AI evidence boundaries.
8. `backend/app/audit/service.py` and `frontend/app.js` — traceability and operator experience.
9. `backend/app/tests/` — behavioral contract, security denials, stale policy, and replay tests.
10. `docs/complaints/COMPLAINT_WORKFLOW_TECHNICAL_HANDOVER.md` — beginner-oriented walkthrough and likely instructor questions.
