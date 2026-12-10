# Data dictionary: Modules 4-6 additions

## Knowledge

| Table / column | Type | Meaning and ownership |
|---|---|---|
| `knowledge_documents.tenant_id` | UUID | Authenticated tenant owner |
| `knowledge_documents.title`, `version` | string | Tenant-provided descriptive metadata |
| `knowledge_documents.status` | string | `indexed` after successful parse/chunk/embed/load |
| `knowledge_documents.storage_key` | string | Opaque server-generated document UUID; not a path |
| `knowledge_documents.embedding_model` | string | Embedding model identifier used for its chunks |
| `knowledge_documents.failure_reason` | text | Reserved diagnostic field; ingestion failures are currently returned before a document row is created |
| `knowledge_chunks.tenant_id`, `document_id` | UUID | Composite tenant/document relationship |
| `knowledge_chunks.chunk_index` | integer | Stable zero-based position within a document |
| `knowledge_chunks.content` | text | Extracted normalized text used for retrieval |
| `knowledge_chunks.content_hash` | string | SHA-256 of normalized chunk text |
| `knowledge_chunks.embedding` | `vector(384)` | Unit-normalized local Sentence Transformers embedding |
| `knowledge_chunks.chunk_reference` | string | Opaque document UUID and chunk position |

## Machine learning

| Table / column | Type | Meaning and ownership |
|---|---|---|
| `ml_models.tenant_id` | UUID | Tenant owner |
| `ml_models.task_type` | string | Current supported task: `purchase_risk` |
| `ml_models.model_name`, `version` | string | Algorithm and generated immutable version |
| `ml_models.status` | string | `candidate`, `active`, or `retired` for service-managed models |
| `ml_models.metadata` | JSON/JSONB | Algorithm, sample count, and label distribution |
| `ml_models.artifact_key` | string | Internal tenant/model UUID-based joblib key; never client supplied |
| `ml_models.training_data_hash` | SHA-256 | Hash of canonicalized training examples |
| `ml_models.metrics_json` | JSON/JSONB | Holdout accuracy and holdout count |
| `ml_models.trained_at`, `created_at` | timestamp | Model lifecycle timestamps |
| `ml_model_deployments.tenant_id`, `task_type` | composite PK | Exactly one deployed model pointer per tenant/task |
| `ml_model_deployments.model_id` | UUID | Composite tenant/model foreign key |
| `ml_predictions.tenant_id`, `request_id`, `model_id` | UUID | Tenant-bound prediction/request/model relationships |
| `ml_predictions.prediction`, `confidence` | string/float | Stored class and maximum predicted class probability |
| `ml_predictions.features_summary` | JSON/JSONB | Supported feature values used for inference |
| `ml_predictions.created_at` | timestamp | Prediction time |

## LLM analysis

| Table / column | Type | Meaning and ownership |
|---|---|---|
| `llm_analyses.tenant_id`, `request_id` | UUID | Composite tenant/request relationship |
| `provider_name`, `model_name` | string | Configured Ollama adapter and model |
| `prompt_version` | string | Prompt contract version |
| `result_json` | JSON/JSONB | Validated advisory summary, risk/alignment, review flag, and verified citations |
| `created_at` | timestamp | Analysis creation time |

## Canonical request types

The existing domain model stores purchase requests as `purchase_request`. The Module 3 ETL
canonicalizer accepts `purchase` as an alias and stores it as `purchase_request`; Modules 4-6
consume that existing canonical value and do not create a second category.

## Module 10 audit and monitoring

| Table / column | Meaning |
|---|---|
| `audit_logs.tenant_id`, `actor_user_id` | Tenant owner and optional acting user |
| `audit_logs.event_type`, `source`, `schema_version` | Stable event classification and producer schema |
| `request_id`, `workflow_run_id`, `decision_id`, `approval_id`, `automation_action_id` | Optional typed links to lifecycle entities |
| `outcome`, `metadata_json` | Outcome plus allowlisted/redacted event metadata |
| `created_at` | Event time; direct update/delete is blocked by DB trigger |

## Module 11 model improvement

| Table / column | Meaning |
|---|---|
| `verified_feedback` | One verified `low`/`elevated` label per tenant/request, with provenance, verifier, and timestamp |
| `model_datasets` | Tenant-owned immutable feature/label snapshot, SHA-256 hash, and train/validation/test counts |
| `model_training_jobs` | Dataset/model references, bounded configuration, lifecycle status, timestamps, and error category |
| `model_promotion_approvals` | Independent approval status, requester/resolver, evaluation metrics, and timestamps |
| `model_drift_reports` | Recent predicted-label distribution, baseline, PSI, threshold, and recommendation |

Dataset snapshots contain allowlisted request features and labels; access remains tenant-restricted. Drift reports are not ground-truth accuracy measurements.
