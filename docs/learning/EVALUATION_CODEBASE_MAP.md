# Evaluation Codebase Map

This guide describes the implementation in this repository snapshot. It distinguishes running code from reserved packages and planned cloud infrastructure. The platform is a modular monolith: one FastAPI application, one PostgreSQL database, capability-oriented services, and a same-origin static dashboard.

## 1. Application entry point and startup

- [`backend/app/main.py`](../../backend/app/main.py) creates the FastAPI `app`, installs the `observe_request` middleware, registers the routers below, and mounts `frontend/` at `/dashboard` when that directory exists.
- Local development uses [`docker-compose.yml`](../../docker-compose.yml), [`backend/Dockerfile`](../../backend/Dockerfile), and the API container's Uvicorn command. The production image entry point is in [`backend/Dockerfile.production`](../../backend/Dockerfile.production): `backend.app.main:app` on port 8000.
- Database engine/session setup is in [`backend/app/db/session.py`](../../backend/app/db/session.py): `engine`, `SessionLocal`, and the request-scoped `get_db()` dependency.
- Alembic loads `Base.metadata` in [`backend/migrations/env.py`](../../backend/migrations/env.py). The migration files are historical schema changes; do not edit or reorder them to explain current architecture.
- `/health` is process liveness. `/health/ready` also checks database readiness. The readiness check does not prove that optional AI providers are available.

## 2. Registered API routers

`main.py` registers these routers with `app.include_router(...)`. Prefixes below are the prefixes declared by each router; some route modules use complete paths in their decorators.

| Router / module | Prefix or route base | Responsibility |
|---|---|---|
| `health_router` — [`api/routes/health.py`](../../backend/app/api/routes/health.py) | `/health` | Liveness and database readiness. |
| `identity_router` — [`identity/router.py`](../../backend/app/identity/router.py) | `/api/v1/auth` | Tenant user registration where enabled, login, current identity, password change. |
| `tenant_records_router` — [`api/routes/tenant_records.py`](../../backend/app/api/routes/tenant_records.py) | `/api/v1` | Tenant-scoped request/user reads, request edits/deletion, authorized attachment retrieval. |
| `imports_router` — [`api/routes/imports.py`](../../backend/app/api/routes/imports.py) | `/api/v1` | CSV preview/import jobs, errors, retry, cancellation, and import history. |
| `integrations_router` — [`api/routes/integrations.py`](../../backend/app/api/routes/integrations.py) | `/api/v1` | Tenant integration configuration, safe connection checks, and import previews. |
| `knowledge_router` — [`api/routes/knowledge.py`](../../backend/app/api/routes/knowledge.py) | `/api/v1/knowledge` | Document upload, metadata/content access, retirement/deletion, and search. |
| `ml_router` — [`api/routes/ml.py`](../../backend/app/api/routes/ml.py) | `/api/v1/ml` | Purchase-risk training/prediction, verified feedback, datasets, promotion review, activation, and drift reports. |
| `analysis_router` — [`api/routes/analysis.py`](../../backend/app/api/routes/analysis.py) | `/api/v1/analysis` | LLM provider status, purchase analysis, and analysis retrieval. |
| `requests_router` — [`api/routes/requests.py`](../../backend/app/api/routes/requests.py) | `/api/v1` | Common tenant-scoped business-request intake. |
| `workflows_router` — [`api/routes/workflows.py`](../../backend/app/api/routes/workflows.py) | `/api/v1/workflows` | Start and inspect/retry/cancel persisted purchase workflow runs. |
| `decisions_router` — [`api/routes/decisions.py`](../../backend/app/api/routes/decisions.py) | `/api/v1` | Purchase and complaint policy lifecycle, purchase decisions, approval assignment/resolution/escalation/cancellation. |
| `automation_router` — [`api/routes/automation.py`](../../backend/app/api/routes/automation.py) | `/api/v1/automation` | Purchase-order mock execution, action history, and mock reconciliation. |
| `audit_router` — [`api/routes/audit.py`](../../backend/app/api/routes/audit.py) | `/api/v1/audit` | Tenant-scoped audit events and request timeline. |
| `monitoring_router` — [`api/routes/monitoring.py`](../../backend/app/api/routes/monitoring.py) | `/internal/metrics` | In-process request metrics. |
| `dashboard_router` — [`api/routes/dashboard.py`](../../backend/app/api/routes/dashboard.py) | `/api/v1/dashboard` | Tenant-scoped dashboard summary, request list, and detail. |
| `platform_admin_router` — [`api/routes/platform_admin.py`](../../backend/app/api/routes/platform_admin.py) | `/api/v1/platform` | First platform-admin bootstrap/login, tenant administration, and platform audit. |
| `tenant_admin_router` — [`api/routes/tenant_admin.py`](../../backend/app/api/routes/tenant_admin.py) | `/api/v1/admin` | Tenant organization, invitations, user status, and roles. |
| `complaints_router` — [`api/routes/complaints.py`](../../backend/app/api/routes/complaints.py) | `/api/v1/complaints` | Complaint processing, review, and resolution/escalation. |
| `financial_transactions_router` — [`api/routes/financial_transactions.py`](../../backend/app/api/routes/financial_transactions.py) | Explicit `/api/v1/...` paths | Financial policy lifecycle and transaction processing/review/mock execution. |
| `domain_workflows_router` — [`api/routes/domain_workflows.py`](../../backend/app/api/routes/domain_workflows.py) | Explicit `/api/v1/...` paths | Employee, vendor-invoice, and operational-issue policies and lifecycle operations. |

The route modules, services, and schemas—not dashboard visibility—enforce authorization. For identity context, study `get_current_user`, `get_current_tenant_id`, and `require_roles` in [`backend/app/identity/dependencies.py`](../../backend/app/identity/dependencies.py), plus `get_accessible_request` in [`backend/app/identity/authorization.py`](../../backend/app/identity/authorization.py).

## 3. Main services and responsibilities

| Area | Source | Main responsibility |
|---|---|---|
| Identity and RBAC | [`identity/service.py`](../../backend/app/identity/service.py), [`identity/security.py`](../../backend/app/identity/security.py), [`identity/dependencies.py`](../../backend/app/identity/dependencies.py) | Password authentication, role lookup, token identity, tenant context, and endpoint role checks. |
| Request schema and state | [`requests/validation.py`](../../backend/app/requests/validation.py), [`requests/status.py`](../../backend/app/requests/status.py) | Common/category payload validation and legal request status transitions. |
| Purchase workflow | [`workflows/service.py`](../../backend/app/workflows/service.py) | Persisted, bounded workflow steps, events, retries, and workflow status. |
| Decisions and approvals | [`decisions/service.py`](../../backend/app/decisions/service.py) | Deterministic purchase and complaint policy evaluation, decision records, approval authority, current-policy checks, and review lifecycle. |
| Complaint workflow | [`requests/complaints.py`](../../backend/app/requests/complaints.py) | Keyword classification/priority, tenant knowledge search, executable complaint-policy evaluation, independent review, resolution/escalation, and lifecycle events. |
| Financial workflow | [`requests/financial_transactions.py`](../../backend/app/requests/financial_transactions.py) | Financial policy validation/evaluation, risk handling, independent review, and idempotent mock action. |
| Employee/invoice/operations workflows | [`requests/domain_workflows.py`](../../backend/app/requests/domain_workflows.py) | Shared deterministic policy and lifecycle implementation for those three request types, including vendor-invoice information resubmission and mock actions. |
| CSV/database ingestion | [`data_ingestion/csv_etl.py`](../../backend/app/data_ingestion/csv_etl.py), [`data_ingestion/service.py`](../../backend/app/data_ingestion/service.py) | Column mapping, normalization, row validation, duplicates, import jobs/errors, and transactional persistence. |
| PostgreSQL integration | [`integrations/postgres_connector.py`](../../backend/app/integrations/postgres_connector.py) | Guarded, read-only source query/import behavior. |
| Knowledge/RAG | [`knowledge/service.py`](../../backend/app/knowledge/service.py), [`knowledge/storage.py`](../../backend/app/knowledge/storage.py) | Parse documents, chunk and embed text, persist tenant-indexed chunks, and retrieve relevant tenant passages. |
| ML and model governance | [`ml/service.py`](../../backend/app/ml/service.py), [`ml/improvement.py`](../../backend/app/ml/improvement.py), [`ml/artifact_storage.py`](../../backend/app/ml/artifact_storage.py) | Purchase-risk training/prediction and controlled dataset, evaluation, promotion, activation, and drift lifecycle. |
| LLM adapter | [`llm/provider.py`](../../backend/app/llm/provider.py), [`llm/service.py`](../../backend/app/llm/service.py) | Ollama/Bedrock provider boundary, structured result validation, and evidence-citation validation. |
| Purchase automation | [`automation/mock_purchase_order.py`](../../backend/app/automation/mock_purchase_order.py) | Revalidate approved purchase authority and payload, persist a mock action, prevent duplicate actions, and reconcile only mock state. |
| Audit and security-denial records | [`audit/service.py`](../../backend/app/audit/service.py) | Append audit events, record safe denial events, and read tenant-scoped timelines. |
| Monitoring | [`monitoring/metrics.py`](../../backend/app/monitoring/metrics.py) | Process-local HTTP request counters/latency summaries; not a durable metrics backend. |

## 4. Database models and migrations

SQLAlchemy entities live in [`backend/app/models/entities.py`](../../backend/app/models/entities.py), re-exported by `backend/app/models/__init__.py`. `backend/app/db/base.py` defines the metadata naming convention. `backend/app/db/tenant_repository.py` centralizes selected tenant-scoped lookups and transitions.

The entity groups are:

- Identity/tenant: `Tenant`, `PlatformAdmin`, `TenantInvitation`, `PlatformAuditEvent`, `User`, `Role`, `UserRole`.
- Requests and history: `BusinessRequest`, `RequestEvent`, `RequestAttachment`.
- Policy/knowledge: `Policy`, `KnowledgeDocument`, `KnowledgeChunk`.
- ML/LLM: `MLModel`, `MLPrediction`, `LLMAnalysis`, `MLModelDeployment`, `VerifiedFeedback`, `ModelDataset`, `ModelPromotionApproval`, `ModelTrainingJob`, `ModelDriftReport`.
- Workflow/decision: `WorkflowDefinition`, `WorkflowRun`, `WorkflowEvent`, `AgentTask`, `Decision`, `ApprovalTask`.
- Integrations/imports/actions/audit: `Integration`, `ImportJob`, `ImportError`, `AutomationAction`, `AuditLog`.

Alembic revisions are under [`backend/migrations/versions/`](../../backend/migrations/versions/); `env.py` imports `Base.metadata`. The code migration chain currently ends at `f11a10d4f221`. This is the repository's migration head, not a statement about any database's applied revision. Existing revision identifiers and files are historical compatibility artifacts and must remain intact.

## 5. Complete purchase-request execution flow

This is a staged API process. No endpoint automatically runs every stage from intake through automation.

1. **Submit:** `POST /api/v1/requests` enters `create_business_request()` in [`api/routes/requests.py`](../../backend/app/api/routes/requests.py). It canonicalizes the request type, calls `validate_request_payload()`, derives tenant identity from the authenticated user, persists `BusinessRequest`, and records the submitted event.
2. **Start evidence workflow:** `POST /api/v1/workflows/purchase-requests/{request_id}` enters `start_workflow()` in [`api/routes/workflows.py`](../../backend/app/api/routes/workflows.py), which calls `start_purchase_workflow()` in [`workflows/service.py`](../../backend/app/workflows/service.py). That creates or resumes a persisted `WorkflowRun` and calls `execute_purchase_workflow()`.
3. **Run bounded steps:** `execute_purchase_workflow()` invokes `_perform_step()` for request validation, tenant context, ML prediction, knowledge retrieval, and LLM analysis. Results and failures become workflow events/tasks and associated evidence records. Success stops at `ready_for_decision`.
4. **Evaluate policy:** `POST /api/v1/decisions/purchase/{request_id}` calls `evaluate_purchase_decision()` in [`decisions/service.py`](../../backend/app/decisions/service.py). It checks the active tenant policy and current request/evidence binding and persists a decision. Policy may reject, hold, approve within configured authority, or create a human `ApprovalTask`.
5. **Resolve required approval:** `POST /api/v1/approvals/{approval_id}/resolve` calls `resolve_approval()`. The service checks tenant, role/assignment, separation of duties, task state, and current policy authority before storing the reviewer outcome.
6. **Execute mock action:** `POST /api/v1/automation/purchase-orders/{request_id}` calls `execute_mock_purchase_order()` in [`automation/mock_purchase_order.py`](../../backend/app/automation/mock_purchase_order.py). It independently revalidates authorization, authoritative decision/approval, current policy, payload binding, and action state. The adapter creates only a database-backed mock PO result; it does not contact an ERP.
7. **Inspect history:** request events, workflow events, decision/approval/action rows, and audit entries are exposed through authorized dashboard and audit timeline routes. Reconciliation is a separate mock-only route.

The ML, knowledge, and LLM outputs are evidence, not permission. A workflow run's success does not itself approve or execute the request.

## 6. The five other business workflows

All five use the common `BusinessRequest` table with category-specific `category_details`, tenant-bound creation, and shared request/audit history. Their policy, review, decision, and action persistence differs by service: for example, complaints record the policy evaluation in request events and resolve internally, while financial/domain mock actions use `AutomationAction`. Their lifecycle calls are separate; they are not auto-started by intake.

| Workflow | Processing and routes | What actually happens |
|---|---|---|
| Customer complaint | [`requests/complaints.py`](../../backend/app/requests/complaints.py): `process_complaint`, `review_complaint`, `resolve_complaint`; routes `/api/v1/complaints/{request_id}/process`, `/review`, `/resolve`; complaint policy endpoints in `api/routes/decisions.py`. | Deterministic keyword category/priority, tenant-scoped knowledge search, ordered executable tenant policy, required reviewer roles, policy-version recheck, and internal resolution or explicit escalation event. It does not create an external action or call the LLM. |
| Financial transaction | [`requests/financial_transactions.py`](../../backend/app/requests/financial_transactions.py): `process_financial_transaction`, `review_financial_transaction`, `execute_mock_financial_transaction`; routes under `/api/v1/financial-transactions/{request_id}` and financial policy routes in `api/routes/financial_transactions.py`. | Deterministic transaction-policy/risk checks, separate human review, policy freshness checks, and a persisted mock transaction action. No payment is sent. |
| Employee request | [`requests/domain_workflows.py`](../../backend/app/requests/domain_workflows.py): `process_domain_request`, `review_domain_request`, `execute_domain_mock`; generic `domain-workflows/{request_type}` routes. | Category-specific payload checks and active employee-request policy evaluation, reviewer authorization, and a mock HR-resolution action. No HR system is called. |
| Vendor invoice | Same `domain_workflows.py` service; includes `provide_invoice_information()` and `/api/v1/domain-workflows/vendor_invoice/{request_id}/information`. | Policy evaluates invoice identity, date/amount and configured rules; additional purchase-order information can return the invoice to processing. Final action is mock-only; no AP/payment service is connected. |
| Operational issue | Same `domain_workflows.py` service and generic domain-workflow routes. | Deterministic severity/policy handling, human review when required, and a mock incident-resolution action. No monitoring/incident provider is called. |

Policies restrict actions and required review but cannot manufacture a user's role. For all workflows, check the service's actor, tenant, state-transition, policy-version and duplicate-action guards before describing a transition as authorized.

## 7. Data ingestion

- CSV endpoints are in [`api/routes/imports.py`](../../backend/app/api/routes/imports.py): preview, create import, list/detail/errors, retry, and cancel.
- `canonical_request_type()`, `validate_mapping()`, `extract_csv()`, field normalizers, and `transform_and_validate()` in `data_ingestion/csv_etl.py` map and validate all six request categories. Invalid rows receive row-level errors; absent required business data is not synthesized.
- `preview_csv()` and `run_csv_import()` in `data_ingestion/service.py` create an import preview/job, persist accepted requests and import errors, detect duplicate identities, and manage import status. Importing a request does not run its workflow or policy automatically.
- `run_database_import()` delegates to the guarded PostgreSQL connector. It is intended to read source data, not execute arbitrary writes against connected systems.

## 8. ML training, evaluation, activation, prediction

The only trained business classifier is the purchase-risk model in [`backend/app/ml/service.py`](../../backend/app/ml/service.py). `PURCHASE_FEATURES` in `ml/schemas.py` lists amount, budget remaining, category, currency, department, and vendor. The estimator combines scikit-learn `DictVectorizer` and `LogisticRegression` and returns `low`/`elevated` risk with confidence and model metadata.

- `train_purchase_model()` trains and persists a candidate model/artifact.
- `prepare_dataset()` builds a snapshot from verified feedback; `train_and_evaluate_dataset()` trains and records holdout metrics.
- `resolve_model_promotion()` records independent promotion review; `activate_purchase_model()` changes the active model pointer only after configured gates and artifact-integrity checks.
- `predict_purchase_request()` loads the tenant's active model and writes a prediction tied to the request/model.
- `create_drift_report()` reports population stability indicators; it does not automatically retrain, demote, or roll back a model.

Incoming requests do not train the model. Current metrics/thresholds are implementation gates, not proof of business fitness, fairness, calibration, or production accuracy. Other five workflow classifiers are deterministic rule/keyword code and are not trained ML models.

## 9. Knowledge ingestion, embeddings, and RAG

[`backend/app/knowledge/service.py`](../../backend/app/knowledge/service.py) contains `parse_document()`, `chunk_text()`, `embed_texts()`, `ingest_document()`, and `retrieve_chunks()`. Text/PDF documents are parsed and split into passages; the configured local Sentence Transformers model (`sentence-transformers/all-MiniLM-L6-v2`) creates 384-dimensional vectors, stored with tenant/document/version metadata and searched through PostgreSQL pgvector using tenant filters. The model weights must already be cached or otherwise available under configured offline behavior; missing weights mean retrieval is unavailable, not a fabricated empty success.

Knowledge is tenant-owned. The purchase analysis/workflow and complaint processor can consume retrieved policy passages. The current five other request workflows do not claim RAG evidence in their decision path. Document file bytes use the configured local or S3 adapter in `knowledge/storage.py`; S3 code and mocks do not prove an AWS bucket has been deployed or exercised.

## 10. LLM provider integration

[`backend/app/llm/provider.py`](../../backend/app/llm/provider.py) defines `AnalysisProvider`, `OllamaProvider`, and `BedrockProvider`. [`backend/app/llm/service.py`](../../backend/app/llm/service.py) selects the configured provider in `create_provider()` and runs `analyze_purchase_request()` for purchase requests. It validates a typed structured response and verifies each quoted citation against retrieved content. Invalid, missing, or unavailable evidence raises an analysis failure.

The LLM supplies an advisory summary/risk/policy-alignment assessment. It cannot set deterministic policy, give a user a role, resolve a human approval, or authorize a business action. Provider adapters existing in code do not establish a live Ollama or Bedrock request; current documentation records no live provider success for this snapshot.

## 11. Deterministic decisions and human approval

Purchase policy and approval logic is in [`backend/app/decisions/service.py`](../../backend/app/decisions/service.py); policy data is held in `Policy`, decisions in `Decision`, and review work in `ApprovalTask`. Complaint rules use `evaluate_complaint_policy()` in the same service. Financial and three domain policies are evaluated by their workflow services. Each policy is tenant-scoped and versioned; those services re-check current policy before review/execution where applicable.

Authorization comes from the authenticated active user, tenant, assigned/configured roles, task state, and service-level separation-of-duties checks. Request owners cannot satisfy an independent reviewer requirement. Policy config can require a role or narrow available outcomes; it cannot grant role membership. LLM/ML outputs do not override a deterministic rejection, hold, or approval requirement.

## 12. Mock automation, audit, and idempotency

- Purchase mock execution and reconciliation: `execute_mock_purchase_order()` and `reconcile_mock_purchase_order()` in [`automation/mock_purchase_order.py`](../../backend/app/automation/mock_purchase_order.py).
- Other actions: `execute_mock_financial_transaction()` and `execute_domain_mock()` in their workflow services.
- `AutomationAction` rows and database uniqueness/payload binding protect replay from creating a second action for the same logical request/action. These properties must be understood as mock-adapter behavior, not proof of exactly-once delivery to a real provider.
- `append_audit_event()` and `record_security_denial()` are in [`audit/service.py`](../../backend/app/audit/service.py). Business request/workflow histories also use `RequestEvent`, `WorkflowEvent`, and `AuditLog` rows.
- Application audit records are append-oriented and have database protection, but a privileged database operator remains outside the application threat boundary. Metrics are process-local and not an audit system.

## 13. Docker and AWS architecture

Local containers are declared in [`docker-compose.yml`](../../docker-compose.yml). Production-oriented API image and Compose configuration are [`backend/Dockerfile.production`](../../backend/Dockerfile.production) and [`docker-compose.production.yml`](../../docker-compose.production.yml). Neither file implies a deployment is running.

Unapplied Terraform source is in [`infra/terraform/`](../../infra/terraform/). The design describes ECS Fargate, RDS PostgreSQL/pgvector, S3, ECR, IAM task roles, Secrets Manager, ALB, ACM/Route 53, CloudWatch, SNS, and budget alerts. The current infrastructure guide records local Terraform provider validation but no AWS plan/apply, resource provisioning, RDS connection, or cloud runtime verification. The demonstration topology uses public-IP ECS tasks and single-AZ RDS as a cost trade-off; it is not the recommended production network pattern. Cost estimates are rough and Bedrock token costs are excluded.

## 14. Functions and files worth studying line by line

1. Startup/router boundaries: `backend/app/main.py` — `app`, `observe_request`.
2. Authentication/tenant context: `backend/app/identity/dependencies.py` — `get_current_user`, `get_current_tenant_id`, `require_roles`.
3. Canonical intake: `backend/app/api/routes/requests.py` — `create_business_request`; `backend/app/requests/validation.py` — `validate_request_payload`.
4. Purchase process: `backend/app/api/routes/workflows.py` — `start_workflow`; `backend/app/workflows/service.py` — `start_purchase_workflow`, `execute_purchase_workflow`, `_perform_step`.
5. Decision/approval: `backend/app/decisions/service.py` — `evaluate_purchase_decision`, `resolve_approval`.
6. Purchase action safety: `backend/app/automation/mock_purchase_order.py` — `execute_mock_purchase_order`, `reconcile_mock_purchase_order`.
7. Complaint policy lifecycle: `backend/app/requests/complaints.py` — `process_complaint`, `review_complaint`, `resolve_complaint`; then `evaluate_complaint_policy` in the decisions service.
8. Other workflows: `backend/app/requests/financial_transactions.py` and `backend/app/requests/domain_workflows.py` — processing, review, and mock execution functions.
9. Import integrity: `backend/app/data_ingestion/csv_etl.py` — `transform_and_validate`; `backend/app/data_ingestion/service.py` — `run_csv_import`.
10. Model lifecycle: `backend/app/ml/service.py` and `backend/app/ml/improvement.py` — training, prediction, approval, activation.
11. Retrieval/analysis boundary: `backend/app/knowledge/service.py` and `backend/app/llm/service.py` — `retrieve_chunks`, `analyze_purchase_request`.
12. Persistence/audit: `backend/app/models/entities.py`, `backend/app/db/tenant_repository.py`, and `backend/app/audit/service.py`.

Useful supporting tests live in [`backend/app/tests/`](../../backend/app/tests/). The project's CI command is `python -m pytest -q -p no:cacheprovider backend/app/tests`; database-backed tests must target a disposable PostgreSQL database accepted by the test fixtures.

## 15. Known limitations and not-implemented features

- No single orchestration endpoint or background worker chains request submission, every analysis stage, decision, review, and action. The purchase evidence workflow is persisted and bounded; subsequent stages are explicit calls. The other five workflows are also manually staged.
- No autonomous agent framework is implemented. `backend/app/agents/` is a documented placeholder; the purchase workflow is ordinary Python service code.
- The only trained classifier is purchase risk. Its current data is demonstration-oriented and does not establish a real tenant's predictive quality. No automatic online training exists.
- RAG depends on PostgreSQL/pgvector and locally available embedding weights. An embedding adapter being present is not proof of a successful current run on another machine.
- Ollama and Bedrock adapters exist, but live provider availability/inference is not established here. No LLM authorizes an action.
- Every external business action is mocked. There are no real ERP, payment, HR, accounts-payable, customer-support, or incident-management connections.
- PostgreSQL RLS is absent; tenant isolation is application-enforced and needs both positive and negative cross-tenant testing.
- Metrics are in-memory. Central alerts, distributed tracing/metrics, rate limiting, high availability, tested cloud backup restore, and production operational ownership are incomplete.
- AWS Terraform is not deployed. There is no account-specific plan/apply, public DNS/TLS verification, cloud database migration, AWS application runtime test, or production readiness determination.
- Dashboard/browser acceptance is incomplete for the latest UI state. Do not infer all-six-workflow browser acceptance from API routes or unit tests.
- Directories such as `backend/app/agents/`, `backend/app/approvals/`, `backend/app/common/`, `backend/app/tenants/`, `infra/compose/`, and `infra/docker/` contain intentionally retained documentation placeholders or package boundaries. Their names do not mean the corresponding separate service implementation exists.

For current operational findings, read the timestamped reports under `docs/release/` and `docs/operations/`; historical reports record prior checkpoints and must not be treated as current runtime proof without checking their date and scope.
