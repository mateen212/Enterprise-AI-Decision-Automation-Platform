# 04. System Architecture

## Shape

The application is a Python FastAPI modular monolith backed by PostgreSQL/pgvector. Routers, domain services, SQLAlchemy entities, and Alembic migrations are grouped by capability under `backend/app`. A static same-origin HTML/JavaScript dashboard is mounted by the API. Docker Compose supports local development.

```mermaid
flowchart LR
  U[User / Dashboard] --> API[FastAPI API]
  API --> ID[Identity and tenant context]
  API --> DB[(PostgreSQL + pgvector)]
  API --> WF[Module 7 workflow]
  WF --> ML[Module 5 prediction]
  WF --> KB[Module 4 retrieval]
  WF --> LLM[Module 6 analysis adapter]
  WF --> D[Module 8 decision API/service]
  D --> A[Human approval record]
  D --> AUTO[Module 9 mock action]
  API --> AUD[Module 10 audit / metrics]
  API --> IMP[Module 11 governed improvement]
  IMP --> DB
```

## Boundaries

The request API accepts all six blueprint categories as tenant-scoped intake. Only purchase requests have the current workflow, decision, approval, and mock automation path; other categories remain submitted for intake and do not expose purchase actions. The purchase workflow exposes an explicit run endpoint that performs validation and evidence steps, then leaves the request `ready_for_decision`. The caller separately evaluates the decision and separately invokes mock automation when authorized. This is a deliberately staged process in the present API, not a single orchestration transaction. Dashboard views data; it does not bypass service-level authorization. Integration adapters for real ERP, payments, or live LLM providers are not implemented.

## Runtime and failure handling

FastAPI middleware adds correlation IDs, bounded request metrics, and structured request logs. Health routes separate process liveness from database readiness. ML/knowledge/LLM/workflow failures are represented in step records and should not silently become approval. Database transactions cover state transitions; provider calls may occur outside a single atomic transaction, so retries rely on idempotency and explicit run/action records.

## Deployment state

Docker build copies the dashboard into the API image. Compose health checks the database readiness endpoint. There is no deployed cloud infrastructure, queue, distributed scheduler, centralized metrics backend, or high availability configuration in this repository.

## Runtime and authorization sequence

```mermaid
sequenceDiagram
  actor User
  participant API as FastAPI
  participant WF as Module 7
  participant ML as Module 5
  participant KB as Module 4
  participant LLM as Module 6 / Ollama
  participant DEC as Module 8
  participant AUTO as Module 9 mock adapter
  participant DB as PostgreSQL
  User->>API: POST /requests
  API->>DB: tenant-bound request + request event
  User->>API: POST /workflows/purchase-requests/{id}
  API->>WF: validate and run bounded steps
  WF->>ML: predict
  WF->>KB: tenant search
  WF->>LLM: structured analysis
  WF->>DB: workflow events, evidence, ready_for_decision
  User->>API: POST /decisions/purchase/{id}
  API->>DEC: evaluate active policy and evidence
  DEC->>DB: decision + optional approval task
  opt Human review is required
    User->>API: POST /approvals/{id}/resolve
    API->>DB: recheck approver authority, resolve task
  end
  User->>API: POST /automation/purchase-orders/{id}
  API->>AUTO: revalidate authority/payload/idempotency
  AUTO->>DB: one mock action + linked event
```

The endpoints are deliberately staged: request creation, workflow, decision evaluation, approval resolution, and automation are distinct calls. There is no single transaction across provider calls or full API orchestration endpoint. Each boundary persists state and revalidates prerequisites. Audit timeline joins typed audit entries with request/workflow/decision/approval/action and evidence records.

## Failure handling and security boundaries

A missing model, invalid evidence, unavailable vector store, or LLM failure is surfaced and recorded; providers do not become authorization. The API remains live during optional provider outages, while readiness currently checks only DB connectivity. Database failure prevents state transitions. Workflow retries are bounded and action execution is idempotent. A timeout from a future live external system could create an uncertain outcome; Module 9 is mock-only and its uncertain-action reconciliation gap remains documented.

Background processing: no separate worker/queue is implemented. Workflow steps and controlled model training run synchronously from API calls. This limits long jobs and requires request timeouts/resource controls before deployment. Tenant checks are server-side on every API; dashboard hidden controls do not grant access.
