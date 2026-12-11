# API contracts: Modules 4-6

All routes below are under `/api/v1` and require a bearer access token. Tenant
ownership is derived from the authenticated user; endpoints do not accept a
tenant ID. Cross-tenant IDs return `404`.

## Knowledge

| Method and path | Access | Contract |
|---|---|---|
| `POST /knowledge/documents` | tenant admin | Multipart `title`, `version`, `file`; supports UTF-8 `.txt` and text-based `.pdf`; returns document metadata |
| `GET /knowledge/documents` | authenticated tenant user | Lists the caller tenant's document metadata |
| `GET /knowledge/documents/{document_id}` | authenticated tenant user | Gets metadata only; never returns a storage path |
| `DELETE /knowledge/documents/{document_id}` | tenant admin | Deletes tenant-scoped chunks and metadata, then the local file |
| `POST /knowledge/search` | authenticated tenant user | JSON `{ "query": "...", "limit": 5 }`; `limit` is 1-10; returns tenant-scoped passages and similarity |

Upload defaults to 10 MiB (`KNOWLEDGE_MAX_UPLOAD_BYTES`). Oversized uploads return
`413`; unsupported, invalid, encrypted, or text-empty documents return `422`.
Embedding or vector-search unavailability returns `503`. Semantic search
requires PostgreSQL with pgvector; SQLite is not a search backend.

## Purchase request intake

| Method and path | Access | Contract |
|---|---|---|
| `POST /requests` | authenticated tenant user | JSON `{ "request_type":"purchase", "payload":{"title":"Laptop","description":"Replacement","amount":1200,"currency":"USD"} }`; creates a submitted `purchase_request` and a request event |

This vertical-slice intake currently accepts only purchase requests. The alias
`purchase` is canonicalized to the existing `purchase_request` domain value.
The authenticated user's tenant and user IDs are assigned server-side; caller
supplied tenant IDs are rejected. Title, description, amount, optional
three-letter currency, and serialized payload size are validated.

## Machine learning

| Method and path | Access | Contract |
|---|---|---|
| `POST /ml/purchase-risk/models/train` | tenant admin | JSON `{"examples":[{"features":{"amount":1200,"category":"computer"},"label":"elevated"}, ...]}`; requires 8-10,000 examples and both labels |
| `POST /ml/purchase-risk/models/bootstrap` | tenant admin, local development only | Accepts at least 40 validated examples (at least 20 per label), stores a hashed `synthetic_demo` snapshot, trains a candidate, and creates a separate promotion review; it never activates a model |
| `POST /ml/purchase-risk/models/{model_id}/activate` | tenant admin | Activates a candidate if holdout accuracy is at least 0.60 |
| `GET /ml/purchase-risk/models` | authenticated tenant user | Lists only the caller tenant's model metadata and evaluation metrics |
| `POST /ml/purchase-risk/requests/{request_id}/predict` | authenticated tenant user | Predicts a stored `purchase_request`; persists prediction and model version |

Training supports only `amount`, `budget_remaining`, `category`, `currency`,
`department`, and `vendor`. It is an explicit administrative operation; normal
request submission/inference does not train a model. Missing deployment returns
`503`; unsupported request types/features return `422`. A prediction response
includes `decision_authority: "advisory_only"`.

The synthetic bootstrap endpoint is denied unless `ENVIRONMENT=development`
and refuses to run when an active purchase-risk deployment already exists. Its
held-out evaluation is synthetic-only and does not establish real-world model
quality. A distinct model approver must resolve the promotion record; an
administrator separately activates an approved candidate. The legacy training
route above does not create a promotion review and is not a substitute.

## LLM analysis

| Method and path | Access | Contract |
|---|---|---|
| `POST /analysis/purchase/{request_id}` | authenticated tenant user | Uses the stored purchase request, active ML signal, and up to five tenant knowledge passages; persists validated structured analysis |
| `GET /analysis/status` | authenticated tenant user | Checks local Ollama reachability and configured model presence; returns sanitized status without endpoint details |
| `GET /analysis/{analysis_id}` | authenticated tenant user | Retrieves an analysis only when it belongs to the caller tenant |

Analysis output includes summary, risk level, policy alignment, a human-review
flag, and exact-quote citations resolved to tenant-owned document/chunk
metadata. High risk or policy conflict cannot be returned without the
human-review flag. It is not a final decision and does not trigger an action.
Missing model/policy/provider returns `503`; nonexistent or cross-tenant
requests return `404`; invalid request category returns `422`.

The only implemented provider is local Ollama via `OLLAMA_BASE_URL` and
`OLLAMA_MODEL`; no provider credential is required. The endpoint must be
loopback/private or Docker Desktop's `host.docker.internal`. Calls have a
configurable timeout (`OLLAMA_TIMEOUT_SECONDS`, default 30 seconds). The current
development machine has no Ollama listener, so live provider completion must be
verified after Ollama is started and the model is available.

## Purchase workflow orchestration

| Method and path | Access | Contract |
|---|---|---|
| `POST /workflows/purchase-requests/{request_id}` | request owner or tenant admin | Starts the tenant-scoped purchase workflow idempotently; repeat starts return the existing run |
| `GET /workflows` | authenticated tenant user | Lists workflow runs for the caller tenant |
| `GET /workflows/{workflow_id}` | authenticated tenant user | Gets a tenant-scoped run |
| `GET /workflows/{workflow_id}/events` | authenticated tenant user | Lists ordered workflow events for the run |
| `GET /workflows/{workflow_id}/tasks` | authenticated tenant user | Lists workflow task state and attempts |
| `POST /workflows/{workflow_id}/retry` | run creator or tenant admin | Retries a bounded set of failed advisory steps |
| `POST /workflows/{workflow_id}/cancel` | run creator or tenant admin | Cancels only before decision handoff |

The workflow validates the purchase, resolves tenant context, invokes ML
prediction and tenant knowledge retrieval, validates an LLM analysis, and then
hands off to Module 8. ML, knowledge, and LLM failures are recorded safely;
workflow code never approves, rejects, or executes a purchase. All resource
lookups include the authenticated tenant ID. Workflow runs and event history
are tenant-scoped, and start/retry operations use database-constrained
idempotency or row locking to prevent duplicate execution.

## Deterministic decisions and approvals

| Method and path | Access | Contract |
|---|---|---|
| `PUT /policies/purchase` | tenant admin | Creates or updates the tenant purchase-policy version |
| `POST /decisions/purchase/{request_id}` | authenticated tenant user | Evaluates a tenant purchase request through the latest active policy |
| `GET /decisions/{decision_id}` | authenticated tenant user | Retrieves a tenant-scoped decision |
| `GET /approvals` | authenticated tenant user | Lists tenant-scoped approval tasks |
| `POST /approvals/{approval_id}/resolve` | admin or approver | Resolves a pending approval; submitters cannot approve themselves |

Purchase-policy rules use tenant-configured `auto_approve_limit`,
`human_review_above`, `require_human_review_for_elevated_risk`,
`reject_policy_conflicts`, `approval_due_hours`, and `approval_roles`.
Missing active policy fails closed to `held`. Invalid stored ML or LLM evidence
fails closed rather than being silently converted into authorization.

## Mock automation

| Method and path | Access | Contract |
|---|---|---|
| `POST /automation/purchase-orders/{request_id}` | tenant admin | Executes one mock purchase-order action after Module 8 authorization |
| `GET /automation` | authenticated tenant user | Lists tenant-scoped automation actions |
| `GET /automation/{action_id}` | authenticated tenant user | Retrieves a tenant-scoped action |
| `POST /automation/purchase-orders/{request_id}/reconcile` | tenant admin | Reconciles a failed mock action without creating a second action |

The mock adapter never calls a live provider and creates no payment or financial
event. An action requires an approved Module 8 decision or an approved human
approval task. Repeated execution returns the existing tenant-scoped action.

Execution accepts optional `workflow_run_id` and `idempotency_key`. Wrong
workflow binding or idempotency-key reuse with different payload data is
rejected.

Execution/reconciliation rejects cancelled or otherwise ineligible requests,
expired/deactivated policies, revoked decisions and approvals whose actor no
longer has an eligible role.

Execution and reconciliation also reject request payload changes after decision
evaluation or approval. The server compares canonical purchase payload hashes;
callers cannot supply or replace the hash.

## Audit and monitoring (Module 10)

| Method and path | Access | Contract |
|---|---|---|
| `GET /audit` | tenant admin or auditor | Filtered, tenant-scoped, paginated append-only event list |
| `GET /audit/events/{event_id}` | tenant admin or auditor | Read one audit event |
| `GET /audit/requests/{request_id}/timeline` | tenant admin or auditor | Merged tenant request and linked lifecycle timeline |
| `GET /internal/metrics` | tenant admin or auditor | In-process HTTP count and duration metrics with bounded labels |
| `GET /health`, `GET /health/ready` | unauthenticated health probes | Liveness and database readiness respectively |

Middleware returns `X-Correlation-ID` and emits structured request summaries. Metrics are process-local and not durable. Audit metadata is allowlisted/redacted; privileged database operators remain outside the tamper-resistance boundary.

## Controlled model improvement (Module 11)

| Method and path | Access | Contract |
|---|---|---|
| `POST /ml/feedback/requests/{request_id}` | admin or model reviewer | Record one verified label for a finalized request; submitter may not verify own request |
| `POST /ml/datasets` | admin or model reviewer | Snapshot tenant verified examples into hashed temporal splits |
| `GET /ml/datasets`, `GET /ml/training-jobs` | admin, reviewer, or model approver | List tenant-owned governance records |
| `POST /ml/datasets/{dataset_id}/train` | admin or model reviewer | Train/evaluate candidate and create promotion review |
| `GET, POST /ml/models/{model_id}/promotion-review` | reviewer/approver to read; admin/model approver to resolve | Independent approve/reject; trainer cannot self-approve |
| `POST /ml/models/{model_id}/drift-check` | admin or model reviewer | Persist predicted-label PSI report; never deploys a model |

Activation remains `POST /ml/purchase-risk/models/{model_id}/activate` for admin and requires an approved review plus artifact checksum validation.

## Dashboard (Module 12)

`GET /dashboard/` serves the same-origin static UI. Its JSON endpoints are `/api/v1/dashboard/summary`, `/api/v1/dashboard/requests`, and `/api/v1/dashboard/requests/{request_id}`. The UI calls the APIs above; server-side authorization remains authoritative. Dashboard API list/detail responses are tenant-scoped and restrict ordinary users to their own requests.
