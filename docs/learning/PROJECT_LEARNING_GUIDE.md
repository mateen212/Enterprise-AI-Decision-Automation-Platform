# Enterprise AI Platform — Project Learning Guide

**Purpose:** explain the platform in approachable terms for a project presentation and guide a developer through the code. This document describes the source implementation and links to dated evidence. A blueprint is intent; it is not proof that a capability is running.

## 1. The business problem

Companies receive requests from employees, customers, vendors, and internal systems. Those requests need to be checked against company rules, sometimes reviewed by a person, acted on safely, and recorded for later explanation.

The shared platform supports six request categories: purchase requests, customer complaints, financial transactions, employee requests, vendor invoices, and operational issues. Each tenant is an organization. The first user-facing slice is purchase requests. Other categories use the shared request and dashboard framework with their own validation and deterministic policy lifecycle.

The central safety rule is that a model or LLM can provide evidence or a recommendation, but it cannot grant a user permission or authorize a sensitive action. Policy evaluation, human review, and automation authorization are separate controls.

## 2. Data architecture

- **Relational source of truth:** PostgreSQL stores tenant, user and role information, requests, policies and versions, workflow/decision/review events, model metadata, and mock automation records. SQLAlchemy maps Python objects to the schema; Alembic describes forward schema changes.
- **Tenant ownership:** tenant-owned records carry a tenant identity and application services scope queries to the authenticated tenant. The application derives tenant context from the authenticated user. PostgreSQL Row-Level Security is not enabled, so database isolation currently relies on application checks and tests.
- **Flexible request details:** common request fields live in the shared business-request record; validated category-specific fields are placed in structured `category_details` within the request payload. Shared validation is used by request intake and CSV mapping.
- **Knowledge data:** uploaded document metadata and chunks are stored in PostgreSQL; vectors use 384-dimensional pgvector embeddings. Local document bytes use tenant/document-scoped filesystem paths. The Boto3 S3 adapter supports write, read, metadata and delete; authorized download routes are admin-only and tenant-scoped. The adapter is mock-tested locally, not run against AWS.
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
3. **RAG:** `backend/app/knowledge/service.py` embeds document chunks with `sentence-transformers/all-MiniLM-L6-v2` and performs tenant-filtered pgvector cosine search. `backend/app/scripts/prepare_embedding_model.py` verifies the local model cache offline by default; the dedicated PostgreSQL acceptance test generated real embeddings and retrieved a synthetic tenant-scoped passage. A historical browser complaint attempt still reported its model unavailable because that older acceptance container did not have the model cache mounted.
4. **LLM:** `backend/app/llm/provider.py` supports Ollama and AWS Bedrock Converse. The local provider checks model presence and has a request timeout; Bedrock is configured through its SDK credential chain and supports foundation model or inference-profile status checks. Output is validated by `backend/app/llm/service.py` and remains advisory. No paid or live provider inference is claimed by this source/configuration work; the historical dashboard check reported Ollama `qwen2.5:3b` unavailable.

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

No AWS deployment exists. Terraform source for a demonstration topology is present under `infra/terraform/`; it has not been initialized with the AWS provider, planned, or applied. The candidate topology is:

- **ECS Fargate** to run the containerized API without managing hosts.
- **RDS for PostgreSQL** as the relational source of truth; confirm pgvector version availability for the selected PostgreSQL minor version and region before choosing it.
- **Private versioned S3** for durable uploaded documents and model artifacts using tenant-prefixed object keys.
- **ECR** for immutable container images.
- **Secrets Manager** for application/database secret references; separate ECS execution and task roles avoid long-lived static AWS keys.
- **IAM task roles** to grant the application only the required object permissions using temporary role credentials.
- **Application Load Balancer + ACM** for HTTPS ingress; Route 53 only if the project has an approved domain.
- **CloudWatch** for structured logs, metrics, dashboards, alarms, and retention.
- **Bedrock** adapter code is implemented for structured advisory analysis, but it has not been invoked against AWS or tested with a live model.

The code-level document adapter is `S3KnowledgeStorage` in `backend/app/knowledge/storage.py`; model artifacts use `S3ModelArtifactStorage` in `backend/app/ml/artifact_storage.py`. Factories select local or S3 from settings. Both use Boto3's credential chain; ECS should supply task-role credentials. Object keys contain opaque tenant/document or tenant/model UUIDs, not user filenames. S3 mock tests cover reads, metadata, tenant-scoped keys and sanitized failures. No real AWS read or write has occurred.

Illustrative application use (not a command to upload data):

```python
storage = create_knowledge_storage(settings)
storage.put(tenant_id, document_id, document_bytes)
```

Before enabling S3 for customer records, run cloud acceptance for upload/download/delete, bucket version recovery, retention, IAM prefix policy and restore. ML model artifact SHA-256 is checked before activation and again before inference; this does not establish a live S3 deployment.

Current preparation documents:

- `infra/terraform/` — unapplied VPC, RDS, S3, ECS, ECR, IAM, HTTPS, logging, budget and alert resources.
- `docs/architecture/AWS_DEPLOYMENT_ARCHITECTURE.md` — current topology, service choices and security boundaries.
- `docs/deployment/AWS_DEPLOYMENT_GUIDE.md` and `docs/deployment/COST_ESTIMATION.md` — operator-run commands and a screening estimate.
- `docs/release/AWS_DEPLOYMENT_REPORT.md` — status: not deployed.

AWS's supported pgvector versions change with engine releases; check the [RDS PostgreSQL extension matrix](https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-extensions.html). The ECS task role is the intended SDK identity mechanism; see [ECS task IAM roles](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-iam-roles.html). The current USD 80–120 monthly range in `docs/deployment/COST_ESTIMATION.md` is a dated screening estimate, not a quote; recalculate in the AWS Pricing Calculator for the selected account, region, and configuration before seeking spending approval.

## 7. Monitoring, security, and cost controls

- **Authorization:** authenticated identity determines tenant. Owners may submit and process where allowed, but owner self-review is denied. A policy can set workflow outcomes and reviewer roles; it cannot grant the human user an RBAC role.
- **Fail closed:** missing policy/evidence, stale policy, missing model prediction, or unavailable provider must hold, reject, or require reprocessing/review according to the implemented workflow. It must not create a privileged action.
- **Idempotency:** mock actions are persisted with stable identity so replay does not create a second action. This is not proof of real-provider exactly-once behavior.
- **Audit:** successful decisions/reviews/actions and security denials are recorded. Cross-tenant denial should not reveal foreign business data.
- **Tenant isolation limitation:** current tests and services apply application-level tenant filters; RLS is absent. Production review must add adversarial tenant tests and decide whether to implement RLS with transaction-scoped context and connection-reuse tests.
- **Monitoring:** readiness reports database connectivity; request/workflow events and audit records provide application history. Production still needs centralized alerts, retention, alert ownership, and operational response drills.
- **Cost:** begin with one small API service, one database, and object storage; scale from measured workloads. Use tags, budgets/alerts, log retention, request/egress controls, and a current calculator estimate. Bedrock inference, multi-AZ database, load balancing, NAT, backups, and traffic transfer can dominate a small demonstration budget.

The Terraform plan uses ECS tasks in public subnets with public IPs to avoid NAT costs; only the ALB can ingress to app port 8000, and the database remains private. This is a cost trade-off. The current DB config uses `sslmode=require`; it encrypts transport but does not verify hostname/certificate. Before customer data, use `verify-full` with a maintained RDS CA bundle. RLS is still absent, Terraform state is local, and no cloud restore has been rehearsed.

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

For AWS, follow the operator guide after reviewing the account, region, cost, IaC and security boundaries. The current continuation did not contact AWS. Terraform formatting was checked; provider-backed validation was not run because no AWS provider plugin was cached and downloads were not made.

## 9. Acceptance evidence and known limitations

The inherited isolated API acceptance report records six synthetic workflow submissions and lifecycle stages; some actions were API-verified and some UI-verified. The current continuation adds a focused SQLite suite and a newly created, isolated PostgreSQL test database; exact final counts and actual RAG verification are recorded in [`docs/testing/ACCEPTANCE_TEST_REPORT.md`](../testing/ACCEPTANCE_TEST_REPORT.md) after completion.

No new browser action is claimed in this continuation unless listed in the acceptance report. Local cached embedding verification and PostgreSQL tests do not establish AWS inference, production model quality, real integrations, RLS, uptime, backup restore, or live ERP behavior.

See [`BROWSER_BASED_FULL_PROJECT_ACCEPTANCE_REPORT.md`](../release/BROWSER_BASED_FULL_PROJECT_ACCEPTANCE_REPORT.md) for the detailed evidence, and [`COMPLAINT_WORKFLOW_TECHNICAL_HANDOVER.md`](../complaints/COMPLAINT_WORKFLOW_TECHNICAL_HANDOVER.md) for complaint architecture and instructor Q&A.

## 10. Five-minute project explanation and study order

**Short explanation:** “This is a multi-tenant FastAPI platform for six categories of business requests. PostgreSQL stores tenant-scoped request and governance records, with pgvector for policy retrieval. Purchase risk can use a governed scikit-learn model; workflow actions remain deterministic and human approval remains separate. Other categories use manual processing and structured tenant policies. Ollama and Bedrock are advisory provider adapters; no LLM can authorize. Document and model-artifact S3 adapters, Terraform source, migration/runbook instructions, and mocked tests are present, but AWS has not been used. Current PostgreSQL tests are run against a disposable database; application filtering rather than PostgreSQL RLS enforces tenant scope. All business integrations remain mock-only, so this is not production readiness.”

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
