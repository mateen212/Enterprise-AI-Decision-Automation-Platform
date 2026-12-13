# 01. Problem and Business Requirements

## Purpose

The platform target is one multi-tenant engine supporting six business request categories. The current implementation provides tenant-scoped intake and a category-specific deterministic policy, review, and mock-action lifecycle for all six categories. Purchase requests additionally have a staged evidence workflow that connects ML prediction, tenant knowledge retrieval, structured LLM analysis, decision evaluation, approval, and mock purchase-order execution. These are controlled demonstration capabilities, not live business integrations or production certification.

## Actors and authority

- Request submitter: creates and tracks their own tenant request.
- Tenant administrator: manages tenant configuration and privileged operations, including policies and model administration.
- Decision evaluator: evaluates requests against active tenant policy.
- Approver: resolves assigned/pending human approvals; self-approval is prohibited.
- Automation executor: tenant administrator invokes the mock action after independent Module 8 authorization.
- Auditor: reads tenant audit evidence.
- Model reviewer/approver: label, review, and promote candidates with independent approval.

Roles are tenant-scoped. Authentication and authorization are enforced by API dependencies/services, not by dashboard visibility.

## Business invariants

- Tenant identity comes from the authenticated context and is included in data access predicates.
- ML/LLM evidence is advisory; Module 8's deterministic policy owns the decision.
- Human approvals are separate records and cannot be resolved by the submitter.
- Authorization is revalidated at automation time, including current roles, policy status, payload integrity, and duplicate action controls.
- The purchase-order adapter is mock-only; no live ERP, payment, or purchasing action exists.
- Audit history is append-oriented and tenant-scoped.

## Scope and acceptance

Modules 1–9 provide foundation through mock automation; Modules 10–12 add audit/monitoring, controlled model improvement, and a small dashboard/deployment description. Workflow steps are currently separate API operations with explicit Module 8/9 handoffs; no single API orchestrates the entire lifecycle. Provider calls and actual AWS deployment remain environment-dependent or unimplemented. Acceptance must include tenant isolation, authority checks, migration rehearsal on disposable copies, and security/regression tests; production readiness is outside the scope of current evidence.

## Product scope from the master blueprint

The shared platform targets six request categories: customer complaints, purchase requests, financial transactions, employee requests, vendor invoices, and operational issues. Reusing tenant identity, request storage, workflow state, deterministic authorization, audit, monitoring, and integration boundaries avoids six separate products with duplicated security and governance. Each category has its own validation and policy behavior. The non-purchase workflows are manually staged by explicit API/dashboard actions; the purchase workflow has separate evidence, decision, approval, and automation calls. There is no single cross-provider orchestration transaction or background queue.

## Functional requirements and current state

- Tenant user can submit and inspect all six request types with category-specific validation, deterministic tenant policy evaluation, independent review where required, mock execution, and lifecycle history: implemented and exercised through disposable PostgreSQL/API tests. New post-login browser verification remains outstanding.
- Purchase request intake additionally validates amount and currency and can enter its governed purchase workflow.
- Workflow validates context and gathers prediction, tenant knowledge, and structured analysis: implemented, external/local Ollama availability is environment dependent.
- Deterministic policy evaluation and human approval: implemented in separate API steps.
- Authorized, idempotent mock purchase-order action and reconciliation: implemented with a known uncertain-action reconciliation limitation in the Module 9 documentation.
- Append-oriented audit timeline and bounded HTTP metrics: implemented; centralized durable metrics and independent audit export are designed/deferred.
- Verified feedback, reproducible candidate evaluation, independent promotion, explicit activation and rollback: implemented in service/API; quality governance thresholds need business approval.
- Dashboard: implemented as a static same-origin MVP with category lifecycle controls and accessible dialogs for the updated workflow actions. Full role-by-role browser acceptance after the latest UI changes remains outstanding. Administration and integration surfaces have the limitations documented in the administration architecture.

## Non-functional requirements

Tenant isolation, authenticated identity, least privilege, deterministic authorization, fail-closed evidence handling, idempotency, payload integrity, migration lineage, auditability, bounded request and query sizes, and no secret logging are core requirements. Availability, recovery objectives, retention periods, throughput, and latency targets are unspecified and must be agreed before production deployment.

## Outcomes and success measures

For the purchase MVP, measure request completion/handoff rate, time to decision, approval queue age, failed/uncertain action rate, duplicate action prevention, provider failure rate, model evaluation by class, and tenant-isolation regressions. The repository currently exposes request/workflow counts and HTTP request metrics; it does not yet provide a durable analytics system for all listed measures. Set baselines and business targets before claiming outcomes.

## Assumptions, risks, and acceptance

Assume each tenant owns its policies, reviewed labels, roles, and retention policy. Risks include stale policies/evidence, provider outages, unsafe local artifact storage, database-operator tampering with audit history, and incomplete production operations. Acceptance for this MVP means the purchase lifecycle can be exercised through its separately documented endpoints with tenant isolation and appropriate approval gates; it does not mean all six workflows or live purchasing integration are complete.
