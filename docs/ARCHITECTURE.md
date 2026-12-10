# Architecture

## Current implementation boundary

The shared FastAPI/PostgreSQL platform and Modules 1-3 provide identity, tenant
context, request storage, data integration, and ETL. Modules 4-6 add knowledge
retrieval, conventional ML inference, and structured LLM analysis. Module 7 adds
tenant-scoped purchase-request workflow orchestration and handoff records.
Module 8 adds deterministic tenant-policy decisions and human approval records.
Module 9 adds only a mock purchase-order adapter; no live external action,
payment, ERP, or financial execution is implemented.

The purchase vertical slice can create a purchase request through
`POST /api/v1/requests`; the authenticated identity supplies `tenant_id` and
`submitted_by`. The route stores the canonical `purchase_request` value and a
submission event before the separate ML and analysis calls.

## Module 4: knowledge retrieval

1. An authenticated tenant administrator uploads a UTF-8 TXT or text-based PDF.
2. The service validates size/type, extracts text, normalizes it, and chunks it
   deterministically.
3. `sentence-transformers/all-MiniLM-L6-v2` generates 384-dimensional
   normalized embeddings on CPU. Model weights are cached under
   `models/artifacts/huggingface`; request/document text is not sent to an
   embedding provider.
4. The original file is saved under a tenant UUID and opaque document UUID in
   local development storage. Chunks and embeddings are stored in the shared
   PostgreSQL database with `tenant_id`; HNSW cosine search filters on that
   tenant and indexed document status.
5. Deleting a document removes its chunks and metadata, then deletes the local
   file. A file cleanup error is surfaced; operators must remove the orphaned
   file. No OCR, DOCX, object storage, scheduled retention, or background
   ingestion is included.

## Module 5: model lifecycle

Tenant administrators submit a bounded set of labeled purchase examples to
train a scikit-learn `DictVectorizer` + `LogisticRegression` candidate. The
service uses a deterministic stratified holdout split, stores its metrics and
training-data hash, and writes a server-generated joblib artifact in the
tenant's model-artifact directory. Candidates are not used until explicitly
activated. Activation requires holdout accuracy of at least 0.60 and serializes
per-tenant updates; a composite primary key in `ml_model_deployments` permits
one deployed model per tenant/task. Inference loads that artifact and stores a
tenant-scoped prediction with model version and limited feature summary.

Requests never train or retrain models. Predictions are advisory signals only;
there is no decision/approval/automation service in this scope. Artifacts are
generated internally and must not be writable by untrusted processes because
joblib uses Python serialization.

## Module 6: structured analysis

The purchase-analysis service combines a tenant-scoped purchase request, its
stored ML signal, and up to five tenant-scoped policy excerpts. It invokes the
configured local Ollama endpoint through an adapter, requests a strict JSON
shape, validates it with Pydantic, and verifies each cited quote against the
retrieved chunk text before persisting a tenant-scoped analysis record.

The output is advisory only. It cannot approve, reject, or execute a purchase.
The adapter disables environment proxy discovery (`trust_env=False`), restricts
the configured endpoint to loopback/private addresses or
`host.docker.internal`, and uses a bounded timeout. Ollama must be reachable
from the API container and the configured model must already be pulled. The
provider is not running in the current development environment; until
configured, analysis fails explicitly with service-unavailable status.

## Migrations and persistence

New schema revisions extend the current `d3e2f1a4c6b8` head in order:

1. `4f2c9a7d1b60`: knowledge text, embedding model metadata, vector column, and
   HNSW index.
2. `8b7e3d1f6c42`: model artifact/evaluation metadata and deployment pointer.
3. `1c6a9f3d8e52`: structured LLM analysis records.

The vector extension is created if absent and deliberately retained on
downgrade. Downgrading the Module 4 revision drops its new content/embedding
columns; downgrading Modules 5-6 drops their added model/analysis columns or
tables. Back up the database before downgrading. These migrations do not alter
historical revisions or Module 3 tables.

## Local configuration

`docker-compose.yml` mounts `./data` for knowledge source files and `./models`
for embedding/classifier artifacts. The default local LLM URL is
`http://host.docker.internal:11434`, model `qwen2.5:3b`. On Docker Desktop, start
Ollama on the host and pull that model before analysis. The embedding model is
downloaded from Hugging Face on first use and cached locally; deployments
without outbound model-download access must pre-populate that cache.
