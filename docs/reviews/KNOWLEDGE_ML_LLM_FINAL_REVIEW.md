# Modules 4-6: Final Code Review and Verification

**Review date:** 2026-12-10  
**Reviewed commit:** `2648c104ebba264b72151cb17651f3832bd3e5db`  
**Branch:** `main`  
**Final verdict:** **READY WITH DOCUMENTED LIMITATIONS**

## Executive verdict

The Modules 4-6 code provides tenant-filtered knowledge retrieval, a tenant-scoped
purchase-risk model lifecycle, and a structured, evidence-cited analysis path.
Fresh and upgrade migrations passed against disposable PostgreSQL databases; the
complete test suite passed. No Critical or High unconditional defect was found.

The result is not a production-readiness certification. Model quality is not
validated beyond a small caller-supplied holdout, LLM prompt injection cannot be
eliminated by prompting or citation checks, and filesystem/database operations
can leave inaccessible orphan files after a process crash. Joblib artifacts must
remain operator-controlled. Live Ollama inference could not be verified because
no Ollama listener was available.

Two clear boundary defects found during review were fixed and tested:

- ML output is now rejected unless the task and label are supported and confidence
  is finite and in `[0, 1]`; an invalid output is not persisted.
- Structured LLM results and citations now reject additional fields, and
  provider-configuration failures return `503` rather than an unhandled `500`.

The PostgreSQL retrieval test was extended to include an inactive document. No
Module 7 work or commit was made.

## Repository preservation

- The worktree was clean before this review. HEAD remains
  `2648c104ebba264b72151cb17651f3832bd3e5db`.
- No existing work was discarded, reset, stashed, or overwritten.
- No historical migration was changed.
- The persistent Compose database was not migrated or written to. All database
  tests and migration exercises used a dedicated PostgreSQL container with
  tmpfs storage; it was removed after testing.
- Review-time changes are limited to the validation fixes, their tests, and this
  report. No commit was created.

## Actual implementation reviewed

- Module 4: document routes, parsing/chunking/embedding and retrieval in
  [knowledge service](../../backend/app/knowledge/service.py),
  [storage](../../backend/app/knowledge/storage.py), and
  [knowledge routes](../../backend/app/api/routes/knowledge.py).
- Module 5: validation, training, activation, artifact loading, and predictions
  in [ML schemas](../../backend/app/ml/schemas.py),
  [ML service](../../backend/app/ml/service.py), and
  [ML routes](../../backend/app/api/routes/ml.py).
- Module 6: Ollama transport and analysis validation/persistence in
  [provider](../../backend/app/llm/provider.py),
  [analysis service](../../backend/app/llm/service.py), and
  [analysis routes](../../backend/app/api/routes/analysis.py).
- Tenant relationships and persistence in
  [entities](../../backend/app/models/entities.py).
- Migrations:
  [Module 4](../../backend/migrations/versions/4f2c9a7d1b60_module_4_knowledge_index.py),
  [Module 5](../../backend/migrations/versions/8b7e3d1f6c42_module_5_ml_registry.py),
  and [Module 6](../../backend/migrations/versions/1c6a9f3d8e52_module_6_analysis_records.py).

## Findings

| ID | Severity | Area | Evidence and assessment | Disposition |
|---|---|---|---|---|
| M4-1 | Low | Reprocessing and duplicate content | There is no in-place reprocessing endpoint. Each upload receives a new document UUID; `(tenant_id, document_id, chunk_index)` prevents duplicate positions within one document, but identical repeated uploads create separate documents/chunks. | Documented limitation; no deduplication behavior is claimed. |
| M4-2 | Medium | Filesystem/database consistency | Ingestion writes the file before committing document/chunk rows and compensates on a SQLAlchemy commit error. Deletion commits row/chunk deletion before unlinking the file. A process crash between these operations, or a failed cleanup, can leave an orphan file. Orphan files have no document metadata/chunks and are not retrievable through the API, but remain on the local storage mount. No cleanup job exists. | Documented limitation; consider a reconciliation/cleanup mechanism before production retention requirements. |
| M5-1 | Medium, conditional | Artifact integrity | Artifact paths are derived from configured root plus tenant/model UUIDs and checked against the root; tenant API input cannot choose a path. However, `joblib.load` deserializes a pickle-based artifact. A party able to write to the artifact mount could execute code in the API process. The docs correctly require operator-only write access; the application does not cryptographically verify artifact contents. | Deployment precondition: keep the artifact mount operator-controlled. If untrusted writes are possible, treat as High and do not freeze for that deployment. |
| M5-2 | Medium | Evaluation quality and leakage | Training uses a deterministic stratified 25% random holdout and `class_weight="balanced"`, and stores label distribution. The only activation metric is accuracy ≥0.60. The minimum eight examples can produce a two-row holdout. There is no deduplication/group split, second metric, confidence interval, fairness evaluation, or external validation; repeated or correlated examples can cross the random split. | Class-imbalance handling is now documented in the Module 5 guide. The guide calls this a demonstration baseline and disclaims generalization/fairness. Not suitable as a production risk model without stronger evaluation. Threshold unchanged. |
| M6-1 | Medium | Prompt injection and recommendation reliability | The system prompt explicitly treats supplied text as untrusted, output is schema-validated, and citations must resolve to retrieved chunks with a matching quote. These checks do not prove the generated summary or risk judgment is correct; retrieved text can still influence the model. There is no deterministic policy engine in this module. | Output remains advisory and cannot modify request status or execute actions. Human review remains necessary; do not treat LLM output as approval. |
| M6-2 | Low | Provider network boundary | `OLLAMA_BASE_URL` is deployment configuration, not tenant input. Arbitrary hostnames/public IPs are rejected; only `localhost`, `host.docker.internal`, or literal loopback/private IPs are accepted. `host.docker.internal` and `localhost` are not DNS-resolved/pinned by this code. | Tenant manipulation is not exposed. Keep the environment and local DNS/host mapping trusted. |
| M6-3 | Low | Request bounds and retries | HTTPX is configured with a 1-120 second timeout (30 seconds default), environment proxies are disabled, and there is no retry loop. A separate absolute wall-clock deadline and response-size cap are not configured. | Retries are bounded at zero. Consider an overall deadline and response-size limit if the provider boundary is exposed to less-trusted local services. |
| M6-4 | Low | Partial pipeline persistence | Prediction persistence commits inside `predict_purchase_request` before retrieval/provider calls. A later retrieval or provider failure can leave a prediction row without an analysis row. It does not update request state or create an approval. | Current behavior is consistent with independently persisted advisory predictions; callers should not interpret a prediction as completion of the full analysis flow. |
| MIG-1 | Low | Historical migration bridge | The `7f4c2a9d1e20` bridge is explicitly a no-op because the historical Module 2 migration file is missing from this repository snapshot. The actual previously-applied database state cannot be verified without that database. The later `d3e2f1a4c6b8` migration checks for the expected schema, creates it only when none of the expected objects exist, and refuses a partial state. Also, the `a31f7c4d9e62` file docstring says it revises `0c386b75639d`, while its `down_revision` and Alembic history correctly point to `7f4c2a9d1e20`. | Not changed per instruction. Fresh and synthetic existing-schema paths passed; the actual legacy database remains unverified. |

No Critical or unconditional High finding was identified.

## Module 4 review

### Retrieval and tenant isolation

`retrieve_chunks` builds one SQL query joining chunks to documents on tenant and
document IDs. The query filters by the requested tenant, non-null embeddings,
and `KnowledgeDocument.status == "indexed"` before ordering/limiting. A real
PostgreSQL test with two tenants and an inactive document returned only the
active document belonging to the caller tenant.

Tenant predicates are also present in list, get, and delete queries. The
PostgreSQL cross-tenant API test changes the resource IDs while using tenant B
and observes `404` for tenant A's document.

### Storage, processing, and lifecycle

Storage paths are rooted under the configured directory and resolved paths are
checked with `is_relative_to`. The route accepts UUID resource IDs, not user
paths. New directories use mode `0700`, files are created exclusively and set
to `0600`; source paths are never returned by the API.

The upload limit is enforced before parsing. TXT/PDF extraction enforces a page
limit and extracted-character limit. Chunking normalizes whitespace and uses
fixed size/overlap. Embedding output is checked against `(number_of_chunks, 384)`,
matching the PostgreSQL `vector(384)` column. Embeddings are generated before
the document is inserted with `status="indexed"`, so a model failure does not
create an indexed document. A commit error rolls back rows and attempts to
delete the stored file.

Deletion removes tenant-scoped chunks and document metadata in one database
transaction, then removes the file. A filesystem failure is surfaced as `500`;
the database rows are already gone and the file may need operator cleanup.
There is no in-place reprocessing API. Repeated uploads are separate documents.
The review verified the deletion ordering and FK constraints in source/schema;
it did not execute a dedicated real-PostgreSQL deletion-route or crash-recovery
test.

## Module 5 review

- Training is admin-only and receives a validated, bounded list of examples;
  supported features and labels are allowlisted. The tenant comes from
  authenticated context, not the training body. Training does not query another
  tenant's examples.
- `training_data_hash` is calculated from deterministic JSON serialization;
  model versions and model IDs are persisted. Artifacts are generated below the
  configured artifact root using tenant/model identifiers.
- Activation locks the tenant row, validates the tenant-owned model and artifact,
  retires prior models, updates the tenant/task deployment pointer, marks the new
  model active, and commits those changes together. The deployment primary key
  permits one pointer per tenant/task. A concurrent real-PostgreSQL test leaves
  one active model and one deployment pointer.
- Prediction requires a deployment and an `active` model with matching tenant,
  task, and model ID. Database constraints bind prediction to tenant/request
  and tenant/model. Prediction does not update request status or write an
  approval/decision; the API labels it `advisory_only`.
- Review hardening now rejects unexpected task/label outputs and non-finite or
  out-of-range confidence before persistence. A test artifact emitting
  `"approved"` is rejected and creates no prediction.
- `class_weight="balanced"` and stratification are present, but accuracy-only
  activation and the small holdout remain material model-quality limitations.

## Module 6 review

- Provider URL, model, and timeout come from deployment configuration. The
  analysis request accepts no provider URL/model override. URL validation rejects
  credentials, query/fragment/path components, arbitrary hostnames, public IPs,
  link-local, and reserved addresses; local/private endpoints are allowed.
- HTTP calls use a configured timeout, `trust_env=False`, and no retry loop.
  Provider exceptions are converted to unavailable responses. Provider
  construction/configuration failures now also map to `503`.
- The prompt says request and policy text are untrusted and prohibits approving
  or authorizing actions. Ollama is asked for a schema with no extra properties;
  Pydantic now rejects extra fields and enforces required fields, enums, lengths,
  citation count, and human review for high risk/conflict.
- Citations are checked against the exact set of retrieved chunk IDs, reject
  duplicates, and require the normalized quote to occur in that chunk. Because
  whitespace is normalized, the check is exact with respect to text content but
  tolerates whitespace differences. Citation validation establishes that a
  quote exists; it does not prove that the summary or risk conclusion follows
  from it.
- Analysis rows persist tenant/request, provider/model, prompt version, result,
  prediction/model references, and `decision_authority="advisory_only"`.
  Provider, schema, retrieval, missing-evidence, invalid-prediction, and
  citation failures do not persist an analysis. The request remains in its
  submitted state. No code path in Modules 4-6 creates approval or executes an
  action.
- Live inference was not performed. `curl` to `127.0.0.1:11434/api/tags` failed
  with connection error 7; no local Ollama listener was available.

## Cross-module integration evidence

The real-PostgreSQL test creates two tenant rows. Tenant A submits a purchase via
the API route; the request is stored as canonical `purchase_request` with a
submission event. A real tenant-specific model is activated and predicts the
request. The tenant-filtered pgvector query returns tenant A's evidence, a
provider test double returns structured cited output, and the analysis row is
persisted with the tenant/request/document references. Tenant B cannot retrieve
tenant A's document, request, model, prediction, or analysis by substituting
UUIDs.

Failure paths were exercised for provider failure, retrieval failure, no
retrieved evidence, invalid structured output, invalid model label/confidence,
and provider-configuration failure. These tests use SQLite and/or injected
provider/retrieval doubles; they demonstrate fail-closed behavior but are not
live Ollama tests. The happy-path PostgreSQL test uses real PostgreSQL for
requests, model training/activation/prediction, vector retrieval, and analysis
persistence, with only the LLM provider replaced by a deterministic test double.

## Migration review and verification

### Ancestry

`0c386b75639d` → `7f4c2a9d1e20` (no-op historical bridge) →
`a31f7c4d9e62` → `b8d42e1c4f90` → `c9d14e6a8b30` →
`d3e2f1a4c6b8` → `4f2c9a7d1b60` → `8b7e3d1f6c42` →
`1c6a9f3d8e52` (head).

The bridge's source says the applied Module 2 revision file is missing from the
repository snapshot. This repo cannot prove what schema an external database
had at that historical revision. The recovery migration's schema inspection
reduces risk by refusing partially matching baselines, but it does not replace
verification against the actual legacy database.

### New migration changes

- **Module 4 / `4f2c9a7d1b60`:** creates pgvector extension if needed; adds
  document `embedding_model` and `failure_reason`, chunk `content` and
  `vector(384)` embedding, and a partial HNSW cosine index. Downgrade drops the
  index and those columns, permanently discarding their data; it leaves the
  vector extension installed.
- **Module 5 / `8b7e3d1f6c42`:** adds model artifact key, training hash, metrics,
  trained/created timestamps, prediction timestamp, and the deployment table
  keyed by `(tenant_id, task_type)` with a composite tenant/model FK. Downgrade
  drops the pointer table and added metadata columns; it does not delete model
  artifacts from disk.
- **Module 6 / `1c6a9f3d8e52`:** creates tenant-scoped analysis records with a
  composite tenant/request FK and tenant/request/time index. Downgrade drops
  the table and all analysis records.

### Actual migration tests

- Fresh disposable PostgreSQL: `alembic upgrade head` succeeded through
  `1c6a9f3d8e52`; `alembic check` reported no new upgrade operations; current
  revision and sole head matched.
- Schema inspection found `vector(384)`, the HNSW cosine index, the vector
  extension, and expected tenant-scoped foreign-key/primary-key constraints.
- Existing-schema exercise: a separate disposable database was upgraded to
  `d3e2f1a4c6b8`, seeded with tenant/user/business-request sentinel rows, then
  upgraded to head. The sentinel request remained present with its original
  `purchase_request` type and payload. `alembic check` passed at head.
- The test fixture database was empty of tenant/request/document/chunk/model/
  analysis test rows after the suite. Both disposable databases used tmpfs and
  were removed. The persistent application database was not used for migration
  testing.

## Test results

The full, unit, PostgreSQL, and focused security suites below were executed
after the final code changes. Migration checks ran against the same unchanged
migration graph; review-time source edits did not alter schema or migrations.

| Category | Executed test | Result |
|---|---|---|
| Complete suite | `python -m pytest -q` with `DATABASE_URL` and `M3_TEST_DATABASE_URL` pointed only at the disposable PostgreSQL database | **83 passed, 4 warnings** |
| Module 4-6 unit tests | `python -m pytest -q backend/app/tests/test_knowledge_ml_llm.py` | **22 passed, 3 warnings** |
| Module 4-6 PostgreSQL integration | `python -m pytest -q backend/app/tests/test_knowledge_ml_llm_postgres.py` | **3 passed, 3 warnings** |
| Focused security/cross-tenant subset | Storage path/mode, host restrictions, timeout, citations, provider/retrieval/invalid-output failures, invalid model output, and two PostgreSQL tenant tests | **17 passed, 3 warnings** |
| Migration checks | Fresh upgrade, existing-schema upgrade with sentinel, `alembic check`, current/head and schema queries | **Passed** |
| Live Ollama | `curl http://127.0.0.1:11434/api/tags` | **Not run: no listener; connection error 7** |

Warnings were Python 3.15 extension deprecations and one existing Starlette
deprecation from the Module 3 retry test; there were no test failures in the
final suite.

## Remaining limitations and recommended follow-up

1. Keep `MODEL_ARTIFACT_ROOT` writable only by the trusted API/deployment
   operator. Consider artifact integrity verification if artifacts can cross a
   trust boundary.
2. Before production risk decisions, add independent representative evaluation,
   deduplication/group-aware splitting, and metrics beyond accuracy. Do not
   change the current activation threshold without a documented policy decision.
3. Keep LLM output advisory and require a human/deterministic policy layer.
   Consider requiring human review for `unknown`/`unclear` results and using
   explicitly delimited/escaped untrusted evidence. Prompting is not a complete
   prompt-injection defense.
4. Add a safe orphan-file reconciliation process or a transactional storage
   design before relying on filesystem deletion for retention guarantees.
5. Verify the no-op Module 2 bridge against a real, backed-up legacy schema
   before upgrading any such database. Do not mark the historical schema as
   verified based only on the fresh-install test.
6. Start the configured local Ollama model and perform a live completion test
   before enabling analysis in an environment that depends on it.

## Review-time changes

- Added invalid model-output checks at prediction and analysis boundaries.
- Made LLM result/citation models reject extra fields.
- Mapped provider construction/configuration failures to HTTP `503`.
- Added failure-path tests and extended the real PostgreSQL retrieval test with
  an inactive document.
- Created this report. No migration, persistent database, or commit was changed.
