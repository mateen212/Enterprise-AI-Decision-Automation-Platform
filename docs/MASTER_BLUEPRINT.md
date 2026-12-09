# Enterprise AI Decision & Automation Platform
## Master Blueprint, Architecture, ER Diagram, Timeline and Expected Outcomes

**Document type:** Project master reference  
**Status:** Blueprint / implementation plan  
**Primary goal:** Build a reusable enterprise platform that receives business requests, analyses them using company data and AI, applies governed decisions, performs permitted actions, and records an auditable history.

---

## 1. Executive summary

The Enterprise AI Decision & Automation Platform is a multi-tenant business platform. Different companies can connect their own data, configure their own policies and approval rules, and process different types of operational requests through one shared platform.

The initial supported request categories are:

1. Customer complaints
2. Purchase requests
3. Financial transactions
4. Employee requests
5. Vendor invoices
6. Operational issues

The platform combines:
- Data ingestion and validation
- Traditional machine learning (classification, prediction and anomaly detection)
- Retrieval-Augmented Generation (RAG) for company-specific policies and documents
- Large Language Models (LLMs) for language understanding and structured analysis
- AI agent orchestration for coordinating workflow steps and approved tools
- A deterministic decision engine for policy, permissions and approval rules
- Human review for sensitive, uncertain or high-risk cases
- Business-system integrations for approved actions
- Audit logs, monitoring and a feedback/model-improvement pipeline

**Important boundary:** an LLM or agent must not independently authorize sensitive financial or business actions. The decision engine enforces deterministic rules and permissions. Human approval is required where configured.

---

## 2. Product scope: what we are building

### 2.1 Shared platform, specialized workflows

We are not building six unrelated AI demos. We are building one shared platform engine with six specialized workflow types.

| Workflow | Example input | AI / data work | Possible governed outcome |
|---|---|---|---|
| Customer complaint | Customer reports a damaged product | Classify severity, retrieve service policy, summarize history | Draft response, create ticket, escalate |
| Purchase request | Employee requests an $8,000 laptop purchase | Validate request, check budget and procurement policy, estimate risk | Approve within authority, reject with reason, or request human approval |
| Financial transaction | Payment or transfer event | Detect unusual patterns, check transaction rules | Allow, flag, hold or route for authorized review |
| Employee request | Employee requests leave or system access | Classify request, retrieve HR policy, check permissions | Route, approve within policy, or escalate |
| Vendor invoice | Supplier submits an invoice | Extract fields, detect duplicates/anomalies, check PO and AP policy | Route for approval or send to authorized payment process |
| Operational issue | A service or machine failure is reported | Classify severity, retrieve SOP, correlate related incidents | Prioritize, assign, escalate or trigger an approved remediation |

The platform shares authentication, tenant isolation, request storage, workflow execution, decision enforcement, audit, monitoring and integrations. Each workflow has its own validation rules, ML task, prompts, policies, agent tools and possible actions.

### 2.2 Example: $8,000 purchase request

1. An employee submits a purchase request.
2. The platform authenticates the user and determines their tenant from the authenticated identity.
3. The intake service validates the request type and required fields.
4. The data layer retrieves authorized company budget, vendor and purchase-history data.
5. The ML service estimates risk or flags unusual patterns using an already-trained model.
6. The knowledge service retrieves the tenant's purchasing policy.
7. The LLM produces a structured analysis with evidence references and uncertainty.
8. A procurement workflow agent coordinates permitted tools and workflow steps.
9. The deterministic decision engine checks amount limits, budget, role permissions, policy conditions and approval requirements.
10. The platform either rejects with a reason, approves within configured authority, or sends the request to a human approver.
11. Only after authorization does the automation service call a business-system API, such as creating a purchase order.
12. The platform records the input, evidence, model/prompt versions, decision, approver and external action in the audit trail.

The $8,000 amount is an example, not a universal approval threshold. Each tenant configures its own thresholds and approval matrix.

---

## 3. Design principles and non-negotiable safeguards

1. **Tenant isolation:** every tenant-owned record and retrieval operation is scoped to the authenticated tenant. Never trust a tenant ID supplied only in a request body.
2. **Governed decisions:** LLM output is evidence or a recommendation, not final authority for sensitive actions.
3. **Human-in-the-loop:** uncertain, high-risk or policy-defined cases go to an authorized human.
4. **Fail closed:** if a required model, policy source or integration is unavailable, do not invent a decision. Hold or route the case for review.
5. **Auditability:** record who submitted, what evidence was used, which model/prompt/rule versions ran, what decision was made, who approved it and what action was executed.
6. **Least privilege:** agents and integrations receive only the tools and permissions required for their workflow.
7. **Data privacy:** one company's records, documents, embeddings and model outputs must not leak to another company.
8. **Model governance:** model updates are evaluated and approved before deployment.
9. **Idempotent actions:** retries must not accidentally create duplicate purchase orders, payments or tickets.
10. **Explainability:** show the policy/rule outcomes and evidence behind a decision; do not present fabricated or hidden reasoning as proof.

---

## 4. High-level architecture

```mermaid
flowchart TB
    U[Employees / Managers / Company Systems] --> API[FastAPI Gateway]
    API --> AUTH[Authentication and Tenant Context]
    AUTH --> INTAKE[Request Intake and Validation]
    INTAKE --> CORE[(PostgreSQL)]
    INTAKE --> ROUTER[Request Type Router]

    ROUTER --> DATA[Tenant-Scoped Data Services]
    DATA --> ML[ML Inference Service]
    DATA --> RAG[Tenant-Scoped Knowledge Retrieval]
    ML --> ORCH[Workflow Orchestrator - LangGraph]
    RAG --> ORCH
    ORCH --> LLM[LLM Provider Adapter]
    LLM --> ORCH
    ORCH --> DEC[Deterministic Decision Engine]
    DEC -->|Needs human approval| HUMAN[Human Review Queue]
    HUMAN --> DEC
    DEC -->|Authorized action only| AUTO[Automation / Integration Service]
    AUTO --> EXT[ERP / HR / Finance / CRM / Ticketing APIs]
    DEC --> AUDIT[Audit and Event Log]
    AUTO --> AUDIT
    CORE --> AUDIT
    AUDIT --> MON[Monitoring and Reporting]

    DOCS[Company Policies / SOPs / Documents] --> INGEST[Document Ingestion]
    INGEST --> EMBED[Chunking and Embeddings]
    EMBED --> VDB[(Tenant-Scoped Vector Index)]
    VDB --> RAG

    FEEDBACK[Human Outcomes / Verified Labels] --> EVAL[Evaluation and Drift Checks]
    EVAL --> TRAIN[Controlled Model Training]
    TRAIN --> REG[Model Registry / Versioned Models]
    REG --> ML
```

### Main architectural layers

| Layer | Responsibility |
|---|---|
| API and identity | Authenticate users, derive tenant context, enforce access |
| Intake | Accept requests from dashboard, APIs, CSV or connected systems |
| Data layer | Validate, clean and retrieve tenant-authorized business data |
| ML engine | Run task-specific prediction, classification or anomaly detection |
| Knowledge engine | Retrieve relevant company policy, SOP and document passages |
| LLM service | Convert unstructured language and retrieved evidence into validated structured analysis |
| Agent/workflow layer | Coordinate workflow steps and call allow-listed tools |
| Decision engine | Apply deterministic policy, thresholds, roles and approval matrix |
| Human review | Collect authorized human decisions and comments |
| Automation | Execute approved, idempotent actions against external systems |
| Audit/monitoring | Record events, outcomes, latency, errors and model quality |
| Learning pipeline | Evaluate models and manage controlled retraining/deployment |

---

## 5. Multi-tenant design

The platform is shared software, not a shared pool of unrestricted company data.

Each tenant has its own:
- Users, roles and permissions
- Business requests and related records
- Policies, thresholds and approval matrix
- Connected systems and integration credentials
- Documents and knowledge index namespace
- Workflow configuration
- Audit trail and operational metrics
- Optional tenant-specific model configuration

The application code and core services can be shared. Tenant data must be isolated in database queries, vector search, file storage, caches, logs, agent tools and integrations. For the first implementation, use PostgreSQL with `tenant_id` on tenant-owned tables and enforce tenant scoping centrally. Add database row-level security as a defense-in-depth measure after the basic access model is tested.

Do not automatically train a separate model for every company. Start with a suitable shared baseline model, evaluate it against each workflow's data, and create tenant-specific models only when there is enough reliable labeled data and a measurable benefit.

---

## 6. Training, inference and knowledge updates

These are three different processes.

### A. Request-time inference
Runs when a new request arrives:
- Validate and preprocess the request
- Run the existing ML model
- Retrieve relevant policy documents
- Call the LLM only when language analysis is useful
- Execute the workflow and decision rules
- Save the result and audit events

A new order or request does **not** retrain the model.

### B. Knowledge update pipeline
Runs when a company policy, SOP or document changes:
- Ingest the new document
- Parse and clean text
- Split into chunks
- Generate embeddings
- Update that tenant's vector index
- Retire or version old content as appropriate

This updates what RAG can retrieve. It does not fine-tune the LLM.

### C. Controlled model-improvement pipeline
Runs on a schedule or when monitoring indicates a problem:
- Collect verified labels and outcomes
- Check data quality and drift
- Evaluate the current model
- Train a candidate only when justified
- Compare candidate and production model on a fixed evaluation set
- Require approval before deployment
- Keep model versions and rollback capability

Fine-tuning is not part of the first MVP. First use clear prompts, RAG, structured output validation, deterministic rules and conventional ML. Consider fine-tuning only if a measured, repeated limitation remains and enough suitable examples exist.

---

## 7. Database design and ER diagram

The ERD below is a logical starting design for the MVP. It is not a final physical schema. Add fields and constraints during implementation, and keep sensitive integration secrets in a secret manager/environment configuration rather than ordinary database columns.

### 7.1 Core entities

| Entity | Purpose |
|---|---|
| tenants | Company/account boundary |
| users | People who access the platform |
| roles and user_roles | Role-based access control |
| business_requests | Common record for all six request types |
| request_events | Status and workflow event history |
| request_attachments | Files attached to requests |
| policies | Tenant-specific business rules and policy metadata |
| knowledge_documents | Source documents used by RAG |
| knowledge_chunks | Chunk metadata and vector references |
| ml_models | Registered model versions and metadata |
| ml_predictions | Predictions linked to a request |
| workflow_runs | Workflow execution instances |
| agent_tasks | Individual agent/workflow tasks |
| decisions | Final governed decision record |
| approval_tasks | Human approval requests and outcomes |
| integrations | Tenant's connected business systems |
| automation_actions | External actions and idempotency status |
| audit_logs | Append-oriented record of important activity |

### 7.2 Mermaid ER diagram

```mermaid
erDiagram
    TENANTS ||--o{ USERS : has
    TENANTS ||--o{ BUSINESS_REQUESTS : owns
    TENANTS ||--o{ POLICIES : configures
    TENANTS ||--o{ KNOWLEDGE_DOCUMENTS : owns
    TENANTS ||--o{ ML_MODELS : configures
    TENANTS ||--o{ INTEGRATIONS : connects
    TENANTS ||--o{ AUDIT_LOGS : records

    USERS ||--o{ USER_ROLES : assigned
    ROLES ||--o{ USER_ROLES : grants

    USERS ||--o{ BUSINESS_REQUESTS : submits
    BUSINESS_REQUESTS ||--o{ REQUEST_EVENTS : tracks
    BUSINESS_REQUESTS ||--o{ REQUEST_ATTACHMENTS : contains
    BUSINESS_REQUESTS ||--o{ ML_PREDICTIONS : receives
    BUSINESS_REQUESTS ||--o{ WORKFLOW_RUNS : starts
    BUSINESS_REQUESTS ||--o{ DECISIONS : receives
    BUSINESS_REQUESTS ||--o{ APPROVAL_TASKS : requires
    BUSINESS_REQUESTS ||--o{ AUTOMATION_ACTIONS : triggers

    KNOWLEDGE_DOCUMENTS ||--o{ KNOWLEDGE_CHUNKS : splits_into
    WORKFLOW_RUNS ||--o{ AGENT_TASKS : contains
    WORKFLOW_RUNS ||--o{ DECISIONS : produces
    DECISIONS ||--o{ APPROVAL_TASKS : may_require
    DECISIONS ||--o{ AUTOMATION_ACTIONS : authorizes

    ML_MODELS ||--o{ ML_PREDICTIONS : produces
    INTEGRATIONS ||--o{ AUTOMATION_ACTIONS : executes_through

    TENANTS {
      uuid id PK
      string name
      string status
      timestamp created_at
    }
    USERS {
      uuid id PK
      uuid tenant_id FK
      string email
      string password_hash
      string status
    }
    ROLES {
      uuid id PK
      string name
    }
    USER_ROLES {
      uuid user_id FK
      uuid role_id FK
    }
    BUSINESS_REQUESTS {
      uuid id PK
      uuid tenant_id FK
      uuid submitted_by FK
      string request_type
      string status
      jsonb payload
      timestamp created_at
    }
    REQUEST_EVENTS {
      uuid id PK
      uuid request_id FK
      string event_type
      jsonb event_data
      timestamp created_at
    }
    REQUEST_ATTACHMENTS {
      uuid id PK
      uuid request_id FK
      string storage_key
      string content_type
    }
    POLICIES {
      uuid id PK
      uuid tenant_id FK
      string policy_type
      string version
      jsonb rules
      boolean active
    }
    KNOWLEDGE_DOCUMENTS {
      uuid id PK
      uuid tenant_id FK
      string title
      string version
      string status
    }
    KNOWLEDGE_CHUNKS {
      uuid id PK
      uuid document_id FK
      string chunk_reference
      int chunk_index
    }
    ML_MODELS {
      uuid id PK
      uuid tenant_id FK
      string task_type
      string model_name
      string version
      string status
    }
    ML_PREDICTIONS {
      uuid id PK
      uuid request_id FK
      uuid model_id FK
      string prediction
      float confidence
      jsonb features_summary
    }
    WORKFLOW_RUNS {
      uuid id PK
      uuid request_id FK
      string workflow_type
      string status
      timestamp started_at
      timestamp finished_at
    }
    AGENT_TASKS {
      uuid id PK
      uuid workflow_run_id FK
      string task_type
      string status
      jsonb output
    }
    DECISIONS {
      uuid id PK
      uuid request_id FK
      uuid workflow_run_id FK
      string outcome
      string rule_version
      string explanation
      timestamp decided_at
    }
    APPROVAL_TASKS {
      uuid id PK
      uuid request_id FK
      uuid decision_id FK
      uuid assigned_to FK
      string status
      timestamp resolved_at
    }
    INTEGRATIONS {
      uuid id PK
      uuid tenant_id FK
      string provider
      string status
    }
    AUTOMATION_ACTIONS {
      uuid id PK
      uuid request_id FK
      uuid decision_id FK
      uuid integration_id FK
      string action_type
      string idempotency_key
      string status
      jsonb result
    }
    AUDIT_LOGS {
      uuid id PK
      uuid tenant_id FK
      uuid actor_user_id FK
      string entity_type
      uuid entity_id
      string action
      jsonb metadata
      timestamp created_at
    }
```

### 7.3 Database implementation notes

- Use UUID primary keys for core entities.
- Put `tenant_id` on every tenant-owned table, including child tables where it improves enforcement and query safety.
- Add composite indexes such as `(tenant_id, created_at)` and `(tenant_id, status)`.
- Add foreign keys and unique constraints, including tenant-aware uniqueness where needed.
- Store flexible request-specific fields in `JSONB` initially, but promote stable, frequently queried fields into typed columns.
- Store uploaded files in file/object storage; keep only metadata and storage keys in PostgreSQL.
- Store vector embeddings in pgvector or a tenant-isolated vector index. The ERD's `knowledge_chunks` table stores metadata; the vector may be held in a vector column or a separate index.
- Keep audit history append-oriented. Restrict update/delete access and record actor, timestamp, tenant, action and correlation ID.
- Never store raw API secrets in `integrations`; store secret references.

---

## 8. Proposed technology stack

Choose tools based on the actual job. Do not add infrastructure merely to make the architecture look enterprise-grade.

| Concern | Initial choice | Why |
|---|---|---|
| Backend API | Python + FastAPI | Clear API contracts and Python AI ecosystem |
| Main database | PostgreSQL | Relational data, transactions, JSONB and constraints |
| Vector search | pgvector | Keeps initial deployment simple and local |
| Data processing | Pandas + SQLAlchemy | Practical ETL and database access |
| Traditional ML | Scikit-learn | Good fit for tabular classification and anomaly baselines |
| Deep learning | PyTorch CPU, optional | Small experiments only; not a dependency for every workflow |
| Embeddings | Sentence Transformers small model | Local document embeddings without a paid embedding API |
| LLM | Provider adapter: free hosted tier if available; optional small local Ollama model | Switch providers without rewriting business logic |
| RAG | Retrieval service over tenant-scoped pgvector | Company-specific policy retrieval |
| Agent orchestration | LangGraph | Explicit workflow state and controlled transitions |
| Decision rules | Python rule/service layer first | Testable deterministic decisions |
| Frontend | Streamlit for MVP; Vue can replace/extend later | Fast internal dashboard; user already has Vue experience |
| Containers | Docker Compose via Colima | Reproducible local services |
| Testing | Pytest + API integration tests | Validate behavior and safety boundaries |
| Model tracking | MLflow later | Add when model versions and experiments need tracking |
| Monitoring | Structured logs first; metrics stack later | Avoid unnecessary memory/CPU overhead |

**Laptop constraint:** target the Intel Mac with 16 GB RAM. Keep the first deployment small: API, PostgreSQL/pgvector and one worker. Use small CPU-friendly models. Do not plan large model training or assume the Radeon GPU will accelerate PyTorch. Hosted LLM inference can be used when a free quota is available, but the application must handle rate limits and provider outages.

---

## 9. Project modules and deliverables

| # | Module | What we build | Acceptance outcome |
|---:|---|---|---|
| 1 | Multi-tenant foundation | Tenant, user, authentication, roles and tenant context | Two test companies cannot access each other's records |
| 2 | Request intake | Common request API, request types, validation and attachments | All six request categories can be submitted and stored |
| 3 | Data integration and ETL | CSV import, validation, normalization and database connectors | Sample business data loads with error reporting |
| 4 | Policy and knowledge engine | Document upload, parsing, chunking, embeddings and tenant-scoped retrieval | A query retrieves only the correct company's policy passages |
| 5 | ML engine | Baseline models for suitable tasks, prediction API and evaluation | Prediction includes model version and measurable evaluation |
| 6 | LLM service | Provider adapter, prompt templates, structured output validation | LLM output follows schema and provider can be switched |
| 7 | Workflow and agent orchestration | LangGraph workflow state, tools and retry handling | A request progresses through traceable workflow states |
| 8 | Decision and approval engine | Rules, thresholds, role permissions and human review | Sensitive actions cannot bypass policy or approval |
| 9 | Automation integrations | Mock ERP/CRM/HR/ticket APIs first; real APIs later | Authorized action executes once and is auditable |
| 10 | Audit and monitoring | Event history, correlation IDs, errors and basic metrics | Each request has a complete trace |
| 11 | Model improvement pipeline | Verified labels, evaluation, drift checks and model registry | Candidate model is compared before controlled deployment |
| 12 | Dashboard and deployment | Tenant dashboard, request queue, approval screens and Compose setup | Demo can be run repeatably on the Mac |

---

## 10. Timeline and milestones

The timeline is an estimate for one learner/developer working part-time while learning and documenting. It is not a guaranteed deadline. The critical path is the common platform foundation and one complete workflow.

### 10.1 Suggested 10-week plan

| Week | Focus | Main work | Deliverable / proof |
|---:|---|---|---|
| 1 | Architecture and foundation | Repository structure, FastAPI skeleton, PostgreSQL, migrations, tenant/user schema | API starts; database migrations work |
| 2 | Identity and isolation | Authentication, roles, tenant context, tenant-scoped repository/service patterns | Automated cross-tenant access tests pass |
| 3 | Request intake | Common request model, six request types, validation, status/events, attachments metadata | Submit and list each request type |
| 4 | Data and knowledge | CSV ingestion, sample datasets, document ingestion, chunking, embeddings, pgvector retrieval | Tenant-specific policy Q&A retrieval demo |
| 5 | ML and LLM services | Baseline ML task, evaluation, model versioning, LLM adapter and structured output | Prediction + structured analysis for a request |
| 6 | Workflow orchestration | LangGraph state machine, procurement workflow nodes, retries and task tracking | Request runs through the procurement workflow |
| 7 | Decision and human review | Deterministic policy rules, approval matrix, review queue and audit events | $8,000 example routes correctly based on configured policy |
| 8 | Automation and dashboard | Mock purchase-order integration, idempotency, Streamlit dashboard | Approved request creates one mock PO; unapproved request cannot |
| 9 | Reliability and security | Failure handling, authorization tests, prompt-injection tests, tenant isolation tests, observability | Demonstrate safe behavior under failures and malicious input |
| 10 | Final integration and evaluation | End-to-end tests, documentation, demo data, architecture explanation and deployment | Repeatable end-to-end MVP demo and technical defense |

### 10.2 After the MVP

| Stage | Additional scope | Expected result |
|---|---|---|
| Expansion 1 | Implement complaint and vendor-invoice workflows using the shared engine | Three usable workflows |
| Expansion 2 | Add financial transaction, employee and operational workflows | All six request categories supported |
| Expansion 3 | Real integrations, stronger RBAC, secrets management, database RLS, backups | More production-ready tenant deployment |
| Expansion 4 | Model registry, drift monitoring, evaluation automation and controlled retraining | Governed model lifecycle |
| Expansion 5 | Load testing, deployment automation, security review and operational runbooks | Production-readiness evidence |

A realistic learning/demo MVP may take around 8–10 weeks at part-time pace. A hardened production SaaS platform requires substantially more work, especially security review, real integrations, compliance, reliability and operational support.

---

## 11. MVP definition: what must work before calling it complete

The MVP is not complete just because an LLM answers a question. It must demonstrate a governed business process.

### Required end-to-end demo

- Create two tenants with separate users.
- Upload separate policy documents for each tenant.
- Submit a purchase request for an $8,000 item under Tenant A.
- Validate required fields and retrieve Tenant A's purchasing policy.
- Run a baseline ML risk prediction and record its model version.
- Run RAG and LLM analysis with structured output and evidence references.
- Apply deterministic rules and the configured approval matrix.
- Route the request to a human approver when required.
- Prevent automation before authorization.
- After approval, execute a mock purchase-order action exactly once.
- Store workflow events, decision, approval and automation result in the audit trail.
- Prove Tenant B cannot retrieve Tenant A's request, policy or vector chunks.
- Simulate LLM/provider failure and show that the system safely holds or routes the request rather than inventing a decision.

### Acceptance tests

1. Cross-tenant API access is denied.
2. Cross-tenant vector retrieval returns no foreign documents.
3. A missing required request field is rejected with a clear validation error.
4. An LLM response that fails schema validation is not used as a decision.
5. A request above a configured approval threshold is routed to the correct approver.
6. An unapproved request cannot trigger a purchase-order action.
7. Replaying an automation request with the same idempotency key does not create a duplicate action.
8. Every final outcome can be traced to its request, policy/rule version, workflow run and actor.
9. Model/provider outage follows a safe fallback path.
10. A candidate model cannot replace the production model without evaluation and explicit deployment approval.

---

## 12. Repository structure

```text
enterprise-ai-platform/
├── README.md
├── docs/
│   ├── MASTER_BLUEPRINT.md
│   ├── ARCHITECTURE.md
│   ├── DATABASE_ERD.md
│   ├── API_CONTRACTS.md
│   ├── SECURITY_AND_TENANCY.md
│   ├── WORKFLOWS/
│   │   ├── purchase_request.md
│   │   ├── customer_complaint.md
│   │   ├── financial_transaction.md
│   │   ├── employee_request.md
│   │   ├── vendor_invoice.md
│   │   └── operational_issue.md
│   └── decisions/
├── backend/
│   ├── app/
│   │   ├── api/
│   │   ├── core/
│   │   ├── tenants/
│   │   ├── users/
│   │   ├── requests/
│   │   ├── data/
│   │   ├── knowledge/
│   │   ├── ml/
│   │   ├── llm/
│   │   ├── agents/
│   │   ├── workflows/
│   │   ├── decisions/
│   │   ├── approvals/
│   │   ├── integrations/
│   │   ├── audit/
│   │   └── monitoring/
│   ├── migrations/
│   └── tests/
├── frontend/
├── data/
│   ├── sample/
│   └── synthetic/
├── models/
├── scripts/
├── infra/
│   ├── docker/
│   └── compose/
└── .env.example
```

Do not create all folders and empty abstractions on day one. Create modules when the corresponding phase begins, while keeping the intended boundaries documented.

---

## 13. Development approach

Build in vertical slices. Each slice should include its database changes, API, tests, documentation and a working demonstration.

Recommended order:
1. Make tenant-aware request storage work.
2. Prove tenant isolation with tests.
3. Add policy retrieval.
4. Add one ML prediction.
5. Add structured LLM analysis.
6. Add workflow orchestration.
7. Add deterministic decision and human approval.
8. Add mock automation and audit.
9. Complete the end-to-end purchase request.
10. Reuse the shared engine for the other five workflows.

Do not start by building six agents, training multiple models, adding Kubernetes, or integrating real finance systems. Those choices add complexity before the core workflow is proven.

---

## 14. Risks and how we reduce them

| Risk | Why it matters | Mitigation |
|---|---|---|
| Tenant data leakage | Exposes private company data | Tenant context enforcement, isolation tests, RLS defense in depth |
| LLM hallucination | Could produce unsupported analysis | Evidence-grounded output, schema validation, deterministic rules |
| Agent tool misuse | Could execute unauthorized actions | Allow-listed tools, least privilege, decision-gated actions |
| Duplicate external actions | Could create duplicate orders/payments | Idempotency keys and action state tracking |
| Provider outage or quota | LLM may become unavailable | Provider adapter, rate-limit handling, safe human-review fallback |
| Weak training labels | Model learns incorrect patterns | Verified labels, data-quality checks and evaluation |
| Scope expansion | Six workflows can overwhelm the build | One shared platform and one end-to-end workflow first |
| Laptop resource limits | Local LLMs and many containers can be slow | Small models, limited services, hosted free tier when available |

---

## 15. Final expected outcome

At the end of the MVP, the project should be a working local multi-tenant prototype that can:

- Accept and track all six types of business requests through a common request model.
- Demonstrate one complete purchase-request workflow from submission to governed decision and mock automation.
- Use traditional ML, tenant-specific RAG and an LLM as separate services with clear responsibilities.
- Route sensitive or uncertain cases to human approval.
- Enforce deterministic business rules before any sensitive action.
- Maintain a traceable audit history.
- Demonstrate tenant data isolation with automated tests.
- Run on the Intel Mac using a restrained Docker Compose setup.
- Explain how the same shared platform can be extended to the other five workflows.

**Not an MVP claim:** this is not yet a certified production finance/ERP automation product. Real payment execution, regulatory compliance, enterprise SSO, high availability, formal security testing and production integrations require additional engineering and review.

---

## 16. Questions every implementation decision must answer

For each module, document:
1. What problem does this module solve?
2. Why is this technology or method being used?
3. What alternatives were considered?
4. Why were those alternatives not selected for this phase?
5. What are the advantages, disadvantages and limits?
6. How is the module tested?
7. What happens when it fails?
8. How does it preserve tenant isolation and authorization?
9. What evidence proves the module is complete?

This blueprint is the source of truth for scope and sequencing. Update it when an architectural decision changes, and record the reason in `docs/decisions/`.
