# Customer Complaint Workflow — Technical Handover

**Purpose:** explain the implemented complaint workflow and its verified limits in plain language.  
**Scope:** current local source at branch `main`, HEAD `368d0b1d04405b7cc9b7455f8f2e064bf17aa5c8`.  
**Evidence note:** source references below use repository paths and line numbers. The test result is copied from the latest acceptance report; tests were not rerun for this handover.

## 1. What is implemented

The complaint workflow is a staged API process, not an automatically running background workflow. A signed-in employee submits a complaint. An administrator or decision evaluator later selects **Triage**. That action deterministically classifies the complaint, attempts tenant-scoped knowledge retrieval, evaluates the active tenant complaint policy, and records the result. A policy-required reviewer can then review it. An authorized non-owner can close or escalate it, subject to the policy and any approval requirement.

The workflow uses the shared `business_requests` and `request_events` tables. It does not have a separate complaint database model, worker, or complaint-specific ML/LLM analysis pipeline.

## 2. Complete lifecycle and evidence

| Stage | Implementation and API | Inputs and outputs | Persistence and errors |
|---|---|---|---|
| Submission and validation | `backend/app/api/routes/requests.py:20-59, 94-160, 166-208`; `POST /api/v1/requests` | Authenticated user sends `request_type=customer_complaint` and a JSON payload. Complaint details require `customer_reference` and `product_or_service`; optional severity must be `normal`, `high`, or `critical`; impact is 0–5; evidence labels must be unique strings. Title/description and payload size are also checked. | Pydantic rejects invalid bodies with HTTP 422. The route derives `tenant_id` and `submitted_by` from the authenticated user, creates a `BusinessRequest` with status `submitted`, and appends a `submitted` `RequestEvent` in one commit. The response says `workflow_support: manual_complaint_triage`. Database errors propagate as request failures; no complaint is silently reported as created. |
| Persistence model | `backend/app/models/entities.py:284-391` (`BusinessRequest`); `:398-457` (`RequestEvent`) | Request payload stores complaint title, description, and category details as JSON. | Tenant-scoped foreign keys and indexes connect requests/events to their tenant and user. No dedicated `Complaint` table is used. |
| Manual triage handoff | `frontend/app.js:458-459`; `POST /api/v1/complaints/{request_id}/process` | UI tells the submitter the complaint remains `submitted` until an administrator or evaluator selects **Triage**. | This is deliberate manual staging in the current implementation. No queue worker or submit-time processing call is present. |
| Authorization and resource lookup | `backend/app/requests/complaints.py:26-38`; `backend/app/api/routes/complaints.py:56-100` | Service receives tenant and actor IDs from authentication dependencies plus a request UUID. | `_context` requires an active tenant, an active user belonging to that tenant, and a complaint request with the same tenant ID and complaint type. Missing, inactive, non-complaint, and cross-tenant resources become “Complaint not found” (HTTP 404), concealing existence. Processing requires `admin` or `decision_evaluator` (403 otherwise). |
| Classification and priority | `backend/app/requests/complaints.py:65-81` | Lowercased description text. | Keyword rules produce category `product_quality`, `billing`, `delivery`, or fallback `service`. Priority is `critical` if description contains injury/unsafe/safety/threat/fraud; otherwise `high` for damaged/broken/charged twice/urgent/unusable; otherwise `normal`. This is deterministic text matching, not an ML classifier. It does not use the submitter’s optional `severity` to set priority; severity can separately participate in policy matching. |
| Knowledge retrieval | `backend/app/requests/complaints.py:82-90`; `backend/app/knowledge/service.py:35-47, 114-134, 190-228`; config `backend/app/core/config.py:125-138` | The description is embedded with the configured Sentence Transformers model; retrieval limit is three. | PostgreSQL/pgvector query filters both chunks and documents by authenticated tenant and includes only indexed documents. Result carries document/chunk IDs, title, and version. No evidence returns `no_tenant_evidence`; embedding/vector failure returns `unavailable` plus an error message. Retrieval failure does not fabricate evidence and does not stop deterministic policy evaluation. A non-PostgreSQL test DB cannot perform semantic retrieval. |
| Policy evaluation | `backend/app/decisions/service.py:292-394, 482-530` | Tenant ID and derived classification/priority plus complaint category details (service, severity, impact, declared evidence labels). | Loads only an effective, active `customer_complaint` policy for that tenant. Missing policy or invalid rules raises `DecisionConflict`; complaint API translates this to HTTP 409. Validated result records policy ID/version, matched rule, outcome, required roles/actions, evidence requirements, explanation, and missing evidence. |
| Process result and history | `backend/app/requests/complaints.py:91-139`; `_event` at `:41-63` | Triage result includes classification, priority, recommendation, decision, policy evaluation, RAG status, evidence references and timestamp. | Policy outcome `reject` moves status to `rejected`; every other outcome moves it to `in_review`. `complaint_processed` is saved as a `RequestEvent` and corresponding audit event in the same commit. Reprocessing under the same policy is rejected as already processed. |
| Human review | `backend/app/api/routes/complaints.py:71-85`; `backend/app/requests/complaints.py:142-165`; request schema `:22-26` | `POST /api/v1/complaints/{id}/review` with `approve`, `reject`, or `request_information` and a nonblank comment. | Requires one of the policy-required reviewer roles and forbids the submitter from reviewing their own request. Review is permitted only in `in_review`, only if policy requires it, and policy outcomes `request_information`/`block_resolution` cannot be approved. Reject moves status to `rejected`; approval and information requests leave status `in_review`. A `complaint_reviewed` event and audit event are persisted. |
| Resolution or escalation | `backend/app/api/routes/complaints.py:87-100`; `backend/app/requests/complaints.py:168-226`; request schema `:28-31` | `POST /api/v1/complaints/{id}/resolve` with action `close_with_response` or `escalate`, plus a comment. | Requires a policy-required role, a non-owner, an allowed policy action, and (when required) a matching policy-version approval. `reject`, `block_resolution`, and `request_information` outcomes block resolution. Close sets `completed`; escalation remains `in_review`, writes explicit `complaint_escalated` event/audit data and returns `escalation_status: escalated`. Duplicate escalation for the same processing event is rejected. Invalid states/actions/policy conditions return HTTP 409. |
| Dashboard and audit history | `backend/app/api/routes/dashboard.py:37-68, 71-150`; `frontend/app.js:40-73, 169-172` | Dashboard fetches request list/detail, then shows complaint status, escalation marker, history and policy evaluation. | History comes from tenant-scoped `RequestEvent` rows; escalation is derived from an escalation event, including after closure. Complaint operations write audit records via `backend/app/audit/service.py:92-135` and `append_audit_event`. Dashboard detail is a read model over the shared request/event/decision-related tables; complaint processing itself does not create purchase workflow runs, predictions, or LLM analyses. |

### Endpoints at a glance

- `POST /api/v1/requests` — submit and persist a complaint (shared intake endpoint).
- `POST /api/v1/complaints/{request_id}/process` — manual triage.
- `POST /api/v1/complaints/{request_id}/review` — human review.
- `POST /api/v1/complaints/{request_id}/resolve` — close or escalate.
- `GET /api/v1/dashboard/requests` and `GET /api/v1/dashboard/requests/{request_id}` — list/detail/history.
- `PUT /api/v1/policies/complaints` — save an immutable policy version as inactive draft.
- `POST /api/v1/policies/complaints/{policy_id}/activate` and `/deactivate` — tenant policy lifecycle.
- `GET /api/v1/policies/complaints` — list policies for roles allowed by the route.

Routes are in `backend/app/api/routes/complaints.py`, `requests.py`, `decisions.py`, and `dashboard.py`.

## 3. Architecture and call flow

```text
Browser form
  -> POST /api/v1/requests (RequestCreate validation)
  -> BusinessRequest + submitted RequestEvent
  -> employee sees manual-triage instruction

Evaluator clicks Triage
  -> POST /api/v1/complaints/{id}/process
  -> authenticated tenant/user + role/resource checks (_context)
  -> deterministic description classification and priority
  -> retrieve_chunks(tenant_id, description) [best effort, PostgreSQL/pgvector]
  -> evaluate_complaint_policy(tenant_id, context) [required, fail closed]
  -> BusinessRequest status + complaint_processed RequestEvent + AuditLog

Authorized non-owner reviewer
  -> POST .../{id}/review
  -> reevaluate current policy and compare with recorded evaluation
  -> state/role/outcome/comment checks
  -> complaint_reviewed RequestEvent + AuditLog

Authorized non-owner resolver
  -> POST .../{id}/resolve
  -> reevaluate/compare current policy; check latest review version and action
  -> completed or in_review + complaint_resolved/complaint_escalated event + AuditLog

Dashboard list/detail
  -> tenant-scoped request/event reads
  -> status, policy explanation, and escalation marker rendered in frontend/app.js
```

FastAPI route handlers validate request bodies, inject the authenticated user/tenant and translate service exceptions into HTTP codes. Domain behavior is in `backend/app/requests/complaints.py`; policy schema/evaluation/version management is in `backend/app/decisions/service.py`. SQLAlchemy models in `backend/app/models/entities.py` persist the shared request, event, policy, user/tenant, and audit entities. The database is PostgreSQL in the normal application configuration; complaint semantic search specifically requires pgvector.

The frontend is static JavaScript, not a separate workflow engine. It invokes the API and refreshes the list/detail view. Hidden buttons are only a usability aid: backend route/service checks remain authoritative.

## 4. Complaint policy rules

### Schema and lifecycle

`validate_complaint_policy` accepts a JSON object with:

- `default_outcome`
- `default_required_reviewer_roles`
- `default_allowed_resolution_actions`
- ordered `rules` (at most 100)

Each rule has a unique simple `id`, a `when` object, `outcome`, optional reviewer roles/actions, required evidence labels, and explanation. Match fields are category, computed priority, supplied severity, product/service, and impact min/max. Unsupported fields/outcomes/actions, invalid role references, duplicate IDs, impossible impact ranges, malformed evidence, or unsafe action combinations are rejected during validation. Reviewer roles are restricted to existing `admin` and `approver` roles; rules cannot create a permission or make a user authorized.

Rules are evaluated in list order. The first rule whose supplied conditions all match wins. With no match, the tenant default is used. Required evidence is compared case-insensitively against the evidence strings submitted in `category_details`; if any are missing, the outcome becomes `request_information` and allowed actions are cleared (unless the configured outcome is already `reject` or `block_resolution`). These evidence labels are user-declared metadata, not verified document uploads.

Policy versions must match `v<major>` or `v<major>.<minor>`. A version is immutable. New versions start inactive. Activation validates the policy, rejects expired policies, deactivates/supersedes the current active version, and writes audit events. Evaluation selects the tenant’s currently effective active, unexpired version. Review and resolution recompute evaluation and require it to equal the saved evaluation; a change means the request must be triaged again. The relevant code is `backend/app/decisions/service.py:397-479, 482-530` and policy API routes `backend/app/api/routes/decisions.py:223-305`.

### Outcomes and behavior

Supported policy outcomes are declared in the decision service constants (`backend/app/decisions/service.py` near the file’s top). Evaluation sets `requires_human_review` false only for `allow_internal_processing`; every other outcome is review-required. `reject` sets the request status to `rejected`. Outcomes other than reject set it to `in_review`, with restrictions enforced at later review/resolution. `request_information` currently clears allowed actions and cannot be approved or resolved.

### Synthetic examples

These are examples of expected behavior from the current code, assuming the described active policy and using invented data.

1. **Damaged appliance, evidence missing.** Description says “The appliance arrived damaged”; details say product is “Example appliance” and evidence is empty. Keyword classification is `product_quality`, priority `high`. If the first matching rule requires `receipt` and `product_photo`, result is `request_information`, with those labels in `missing_evidence`, no allowed resolution action, and status `in_review`. A reviewer cannot approve while that policy outcome applies.
2. **Safety incident.** Description contains “unsafe” or “injury”, so priority is `critical`; category falls back to `service` unless product-quality/billing/delivery terms also match. A matching critical rule can return `escalate`, require `approver`, and allow only `escalate`. Triage status is `in_review`; an authorized non-owner approver can record an escalation, leaving status `in_review` with a persisted escalation event and marker. It is not an external incident-management integration.
3. **Duplicate billing charge.** Description says “charged twice”; category is `billing`, priority `high`. If no rule matches, the tenant default applies. For a default requiring human review and permitting `close_with_response`, an authorized non-owner reviewer can approve; the same/current policy evaluation must still match, and the permitted close action then sets status `completed`.
4. **No active policy.** Triage cannot produce an invented default: evaluation raises a conflict, the API returns 409, and no successful `complaint_processed` event is committed.

## 5. Security model

- **Tenant isolation:** tenant ID comes from the authenticated identity dependency, not the request body. Service lookups include both tenant ID and request ID; knowledge search filters on tenant ID; dashboard queries and request history use tenant ID. Relevant references: `backend/app/api/routes/complaints.py:56-100`, `backend/app/requests/complaints.py:26-38`, `backend/app/knowledge/service.py:203-215`, and `backend/app/api/routes/dashboard.py:47-63, 78-125`.
- **Role checks:** processing requires `admin` or `decision_evaluator`; policy writing/activation/deactivation requires tenant `admin`; policy listing permits `admin` or `decision_evaluator`; review/resolution requires at least one role from the active policy’s allowed reviewer list, which validation restricts to `admin`/`approver`.
- **No self-review:** review and resolution explicitly reject the request submitter even if that user has a permitted role (`backend/app/requests/complaints.py:145-146, 171-172`).
- **Cross-tenant denial:** unknown/cross-tenant IDs are returned as 404 so the caller cannot distinguish them. Denial audit is written in the actor’s own tenant. For cross-tenant attempts, the target request is not linked into the actor’s timeline and foreign tenant/request contents are not queried into the audit metadata. The opaque supplied UUID may be stored as `entity_id`; it reveals no payload. Same-tenant forbidden attempts may link to that same-tenant complaint.
- **Denial audit behavior:** `record_security_denial` records `security_operation_denied`, actor, timestamp, action, resource type, reason code, HTTP status, and outcome. It commits best-effort and rolls back if audit persistence fails; the route still returns denial. Audit records do not contain the foreign resource data.
- **Fail-closed boundaries:** missing/invalid active policy blocks triage; stale policy evaluation blocks review/resolution; policy-incompatible action blocks resolution; missing evidence requests information; unavailable knowledge is marked unavailable and does not become fabricated citations. The LLM is not part of this authorization path.
- **Important nuance:** policy rule role lists choose which existing role may review a given case. They do not elevate an actor’s actual role. Service checks compare assigned roles separately.

## 6. ML, LLM, and RAG — actual status

| Capability | Actual implementation |
|---|---|
| Complaint classification | Deterministic keyword matching in `complaints.py`; not ML. |
| Complaint priority | Deterministic keyword matching in `complaints.py`; optional submitted severity is a separate policy condition, not the computed priority. |
| Complaint LLM analysis | Not implemented in this complaint path. The frontend’s structured analysis endpoint is for purchase requests (`frontend/app.js` around lines 488-500). Do not say an LLM analyzed a complaint. |
| Complaint RAG | The service actually calls `retrieve_chunks` during triage. On PostgreSQL with pgvector and model weights available it embeds the complaint description and searches indexed tenant documents. It records retrieved document/chunk references. This does not itself mean an LLM consumed or summarized those chunks. |
| Embedding model | Default `sentence-transformers/all-MiniLM-L6-v2`, configured in `backend/app/core/config.py:125-138`; loaded CPU-only in `backend/app/knowledge/service.py:39-47`. `EMBEDDING_LOCAL_FILES_ONLY` controls whether the loader may use only local files. |
| Offline condition | In the latest acceptance report, read-only cache inspection found only a `.no_exist` marker and no model snapshot/weights. With local-only mode enabled, a missing model raises `EmbeddingUnavailable` with an explicit message; no network workaround is used. To enable local retrieval, the exact model snapshot and required tokenizer/config/weights must already be installed in the configured cache path, then the application can run with `EMBEDDING_LOCAL_FILES_ONLY=true`. This handover did not inspect or change the cache. |

Knowledge availability is advisory to complaint policy, but it is not represented as successful when the model/search backend is unavailable. The policy engine independently makes the deterministic authorization decision.

## 7. Testing and evidence status

Latest reported command from the Phase 4 section of `docs/release/BROWSER_BASED_FULL_PROJECT_ACCEPTANCE_REPORT.md`:

```text
python -m pytest -q -p no:cacheprovider backend/app/tests/test_customer_complaint_workflow.py backend/app/tests/test_purchase_request_workflow.py backend/app/tests/test_mock_purchase_order_automation.py backend/app/tests/test_identity.py -k 'not test_postgres'
```

Reported result: **77 passed, 5 deselected, 3 warnings in 28.43s; exit code 0.** This was run in a fresh disposable container, network disabled, source mounted read-only, with `HF_HUB_OFFLINE=1` and an isolated SQLite URL. The five deselections were PostgreSQL-named tests; PostgreSQL integration behavior was not tested. The three warnings were dependency deprecations (`builtins.Backend`, `builtins.BuildLayout`, `builtins.DigestAlgorithm`). The result is historical report evidence; it was not rerun for this document.

### Complaint tests (`backend/app/tests/test_customer_complaint_workflow.py`)

- `test_triage_classifies_prioritizes_retrieves_tenant_evidence_and_audits` — deterministic triage result, tenant evidence and audit.
- `test_complaint_intake_rejects_missing_fields_and_invalid_payload` — invalid complaint structure/values.
- `test_knowledge_failure_still_routes_to_human_review` — retrieval failure is explicit while policy path remains safe.
- `test_complaint_policy_match_and_required_evidence_change_the_decision`, `test_policy_required_evidence_blocks_approval_until_supplied` — matching and evidence gates.
- `test_resolution_actions_and_escalation_are_enforced`, `test_authorized_reviewer_cannot_escalate_when_policy_prohibits_it` — permitted and prohibited actions.
- `test_missing_or_invalid_policy_fails_closed` — no unsafe fallback without valid active policy.
- `test_policy_management_requires_admin_and_versions_are_immutable`, `test_policy_cannot_grant_an_approver_role_the_admin_role`, `test_policy_evaluation_is_tenant_specific` — policy admin boundary, immutable versions, role limit and tenant scope.
- `test_policy_supersession_requires_reprocessing_before_review`, `test_prior_policy_approval_cannot_authorize_resolution_after_reprocessing` — stale evaluation and approval rejection.
- `test_priority_severity_product_and_customer_impact_conditions`, `test_reject_block_resolution_and_internal_processing_outcomes` — policy predicates/outcomes.
- `test_owner_cannot_review_or_resolve_and_cross_tenant_is_hidden`, `test_review_then_resolution_records_completion_and_blocks_invalid_transitions`, `test_rejected_complaint_cannot_be_resolved`, `test_request_information_does_not_authorize_resolution_or_reprocessing` — lifecycle and restrictions.
- `test_complaint_api_lifecycle_and_dashboard_history`, `test_denied_api_operations_are_audited_in_actor_tenant_only`, `test_denial_audit_failure_preserves_forbidden_response` — API, audit and denial behavior.
- `test_complaint_intake_handoff_escalation_and_dashboard_consistency` — manual triage UI/API contract, escalation and status consistency.
- `test_embedding_model_honors_local_only_and_reports_cache_miss` — offline model behavior.

### Regression suites included

- `backend/app/tests/test_purchase_request_workflow.py` — purchase workflow transitions, tenant-scoped reads, request validation, retries and workflow API; its PostgreSQL-specific tests were deselected.
- `backend/app/tests/test_mock_purchase_order_automation.py` — payload integrity, authorization, approval gates, idempotency, revocation, failure/reconciliation; PostgreSQL/concurrency test was deselected by the command filter.
- `backend/app/tests/test_identity.py` — login/token/profile, tenant registration/request intake, password/configuration security behavior.

The report also records `node --check frontend/app.js`, `node --check frontend/platform.js`, and `git diff --check` passing in that prior run. No browser automation was available: the browser acceptance is explicitly incomplete. Live PostgreSQL retrieval and lifecycle, PostgreSQL concurrency/constraints, rendered UI behavior, and current persistent database revision were not verified. The latest report says the persistent development database was not queried or modified.

## 8. Remaining limitations and instructor-safe wording

1. Complaint triage is manually triggered; it is not an automatic background process.
2. Classification and priority are simple keywords and can misclassify phrasing, languages, or context.
3. Complaint LLM analysis is absent. RAG retrieval is attempted, but retrieved text is not passed through an implemented complaint LLM analysis step.
4. The inspected local embedding cache lacked model weights in the last report, so real local semantic retrieval was not available then. The final 77-test result used stubs/offline test behavior, not a live vector query.
5. Evidence requirements compare submitter-provided labels, not independently verified attachments.
6. The current `request_information` result is restrictive: review leaves status in `in_review`, but same-policy reprocessing is rejected and there is no complaint-specific “supply requested evidence and resume” endpoint in this lifecycle. Treat this as an incomplete loop, not a complete customer follow-up capability.
7. Escalation records an internal state/event; it does not notify an external team or create an external case.
8. Browser and PostgreSQL integration acceptance remain incomplete. Do not claim production readiness.

## 9. Twenty likely instructor questions

1. **What problem does this workflow solve?** It records customer complaints and applies a tenant’s deterministic review and resolution rules with history.
2. **Why use a shared request table?** It lets the platform share identity, tenant ownership, status, and event history across request types.
3. **When does processing start?** After an administrator or decision evaluator selects Triage; submission alone only stores the complaint.
4. **How is the tenant chosen?** From the authenticated user on the server, not from a client-supplied tenant ID.
5. **What validates an intake?** Pydantic request schema and complaint-specific checks for required details, severity, impact and evidence labels.
6. **How is complaint category chosen?** By ordered keyword checks for product quality, billing and delivery; otherwise service.
7. **Is that an ML model?** No. It is deterministic keyword logic.
8. **How is priority chosen?** Critical words win, then high words, then normal.
9. **Does supplied severity control priority?** No; it may be used as a separate policy match condition.
10. **What does the policy contain?** A version, default outcome/roles/actions and ordered conditional rules with optional evidence requirements and explanations.
11. **Which matching rule wins?** The first rule in the configured list whose conditions all match.
12. **What happens if no rule matches?** The policy’s tenant-specific default is used.
13. **What if evidence is missing?** The outcome becomes `request_information` and resolution actions are removed, unless the policy already rejects or blocks resolution.
14. **Can a policy make an employee an approver?** No. Only existing admin/approver roles are accepted, and the service checks the user’s actual assigned roles.
15. **Can the request owner approve their own complaint?** No. Review and resolution explicitly reject the owner.
16. **What happens if a policy changes after triage?** Recomputed evaluation differs from the recorded one; review/resolution is rejected until re-triage.
17. **What is RAG doing?** It embeds the complaint and queries indexed tenant document chunks, returning source references when available.
18. **Does an LLM decide the outcome?** No. This complaint path has no LLM analysis; policy evaluation is deterministic.
19. **What does escalation mean?** It persists an escalation event while status remains `in_review`; there is no external ticket or notification integration.
20. **What test evidence exists?** The latest report records 77 passed, 5 PostgreSQL tests deselected, and 3 dependency warnings in an isolated network-disabled SQLite test container; browser and PostgreSQL integration acceptance remain incomplete.

## 10. Five difficult scenario questions

1. **A request owner also has the approver role. Can they resolve it?** No. The service checks both the policy role and that actor ID differs from `submitted_by`.
2. **The policy is superseded after a reviewer approved. Can the old approval close the complaint?** No. Resolution recomputes the current policy evaluation and requires the latest review to reference the same policy ID/version.
3. **The embedding model is unavailable but the policy is active. What happens?** Triage records knowledge as unavailable with an error, then continues deterministic policy evaluation. No retrieval success is claimed and no external download should be used as a workaround.
4. **A foreign tenant sends a known complaint UUID. What does the API reveal?** It returns 404. The audit entry is in the caller’s tenant and stores an opaque resource identifier without the foreign request data or target tenant linkage.
5. **A user submits no required proof and then asks for information. Can the employee attach proof and continue?** Not through the current complaint lifecycle. The policy blocks approval/resolution, while same-policy reprocessing is rejected; a resumable evidence-supply path remains a limitation.

## 11. Five-minute explanation script

> This project’s complaint workflow is one part of a shared multi-tenant platform. A complaint is stored in the common business request table with the authenticated user’s tenant and submitter. The API validates the title, description, required complaint details, optional severity and impact, and evidence labels. It also writes a submission event.
>
> Processing is a separate manual step. An administrator or decision evaluator selects Triage. The backend checks that the tenant and user are active, that the complaint belongs to that tenant, and that the user has an allowed role. It classifies the text using deterministic keywords and assigns priority using another set of keywords. This is not an ML classifier.
>
> The service next attempts semantic search over indexed documents using a Sentence Transformers embedding model and PostgreSQL pgvector. The query is tenant-filtered. If the model or vector search is unavailable, the result says knowledge is unavailable; it does not fabricate evidence. The complaint workflow does not currently call an LLM.
>
> The required decision step is a tenant-specific executable complaint policy. The platform validates policy structure, role names, actions, match fields and versions. Rules are checked in order and the first match determines the outcome; otherwise the tenant’s default applies. Required evidence is currently checked against labels supplied with the request, so this is not proof verification. Missing evidence can change the result to request information and remove resolution actions.
>
> For human review, the backend requires a role allowed by the policy and prevents the request owner from reviewing or resolving their own case. Review and resolution compare the current policy evaluation with the saved version, so a superseded policy or stale approval cannot authorize a close. Closing records `completed`; escalation records an explicit event and leaves the complaint `in_review`. Both request events and audit events preserve the history.
>
> Tests cover the policy rules, roles, tenant isolation, stale policies, denial audits, escalation, offline model behavior and purchase workflow regressions. The latest reported run was 77 passed, 5 PostgreSQL tests deselected and 3 warnings in an isolated SQLite container. Browser acceptance and live PostgreSQL integration are still incomplete, so I describe this as an API-tested implementation, not production-ready.

## 12. Files to study line by line

1. `backend/app/api/routes/requests.py:20-59, 94-160, 166-208` — payload validation, tenant-derived submitter, persistence and manual workflow marker.
2. `backend/app/requests/complaints.py:26-63, 65-139, 142-165, 168-256` — service lifecycle, authorization, history, escalation and stale-policy checks.
3. `backend/app/decisions/service.py:292-394, 397-479, 482-530` — policy validation, version activation/supersession and ordered evaluation.
4. `backend/app/api/routes/complaints.py:19-100` — API schemas, endpoint dispatch, HTTP error mapping and denial auditing.
5. `backend/app/api/routes/decisions.py:223-305` — policy API and authorization.
6. `backend/app/models/entities.py:284-457, 1805-` — request/event/audit persistence and tenant-aware foreign keys.
7. `backend/app/knowledge/service.py:35-47, 114-134, 190-228` — model loading, local-only behavior, vector query and tenant filter.
8. `backend/app/api/routes/dashboard.py:37-150` and `frontend/app.js:40-73, 169-172, 458-459` — dashboard read model and UI handoff.
9. `backend/app/tests/test_customer_complaint_workflow.py` — focused complaint scenarios listed above.
10. `docs/release/BROWSER_BASED_FULL_PROJECT_ACCEPTANCE_REPORT.md`, Phase 4 — exact test setup/result and explicit browser/database limitations.

## 13. Verification and Git state for this handover

Read-only inspection at handover start found branch `main`, HEAD `368d0b1d04405b7cc9b7455f8f2e064bf17aa5c8`, tracking `origin/main` and ahead by one commit. `git status --short --branch` showed no staged, unstaged, or untracked files. The requested handover path did not exist. No tests were run; no database, AWS, credentials, browser, or external service was accessed. No existing file was changed.

This handover document is the only file created by this task. The persistent database revision is intentionally not reported because it was not read. Browser acceptance remains incomplete as recorded in the acceptance report.
