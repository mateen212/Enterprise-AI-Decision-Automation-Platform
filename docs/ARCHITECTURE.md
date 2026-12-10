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

Alembic is the schema source of truth. The existing chain includes the Module 4-6
knowledge, model, and analysis revisions, the Modules 7-9 decision-authority
revision `d5b4e0a7c91f`, then Module 10 audit revision `e10a10d4f221` and
Module 11 model-governance revision `f11a10d4f221`. Module 12 adds no database
schema. Review migration parent IDs and constraints in
`backend/migrations/versions/`; run migration rehearsals only on disposable
databases. The audit immutability migration is forward-only.

## Local configuration

`docker-compose.yml` mounts `./data` for knowledge source files and `./models`
for embedding/classifier artifacts. The default local LLM URL is
`http://host.docker.internal:11434`, model `qwen2.5:3b`. On Docker Desktop, start
Ollama on the host and pull that model before analysis. The embedding model is
downloaded from Hugging Face on first use and cached locally; deployments
without outbound model-download access must pre-populate that cache.

## Modules 7-12 architecture boundary

Modules 7-9 provide staged workflow, deterministic decisions/human approvals, and
mock automation. Module 10 adds correlated audit timelines and bounded process
metrics. Module 11 adds verified labels, immutable snapshots, candidate evaluation,
independent promotion, explicit activation, and advisory drift reports. Module 12
serves a same-origin static dashboard. The dashboard calls the same APIs and is not
an authorization boundary. See `docs/modules/` and `docs/architecture/` for
responsibility, operation, and limitation details.

## Architecture documentation index

- [Problem and business requirements](architecture/01_PROBLEM_AND_BUSINESS_REQUIREMENTS.md)
- [Data architecture](architecture/02_DATA_ARCHITECTURE.md)
- [AI/ML architecture](architecture/03_AI_ML_ARCHITECTURE.md)
- [System architecture](architecture/04_SYSTEM_ARCHITECTURE.md)
- [Technology decisions](architecture/05_TECHNOLOGY_DECISIONS.md)
- [Proposed AWS deployment](architecture/06_AWS_DEPLOYMENT_ARCHITECTURE.md)
- [Monitoring, security, and cost](architecture/07_MONITORING_SECURITY_COST.md)
