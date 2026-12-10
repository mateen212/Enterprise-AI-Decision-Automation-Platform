# Database ERD additions: Modules 4-6

```mermaid
erDiagram
    TENANTS ||--o{ KNOWLEDGE_DOCUMENTS : owns
    KNOWLEDGE_DOCUMENTS ||--o{ KNOWLEDGE_CHUNKS : contains
    TENANTS ||--o{ ML_MODELS : owns
    TENANTS ||--o{ ML_MODEL_DEPLOYMENTS : selects
    ML_MODELS ||--o{ ML_MODEL_DEPLOYMENTS : deployed_as
    TENANTS ||--o{ ML_PREDICTIONS : owns
    BUSINESS_REQUESTS ||--o{ ML_PREDICTIONS : receives
    ML_MODELS ||--o{ ML_PREDICTIONS : produces
    TENANTS ||--o{ LLM_ANALYSES : owns
    BUSINESS_REQUESTS ||--o{ LLM_ANALYSES : analyzed

    KNOWLEDGE_DOCUMENTS {
      uuid id PK
      uuid tenant_id FK
      string title
      string version
      string status
      string storage_key
      string embedding_model
    }
    KNOWLEDGE_CHUNKS {
      uuid id PK
      uuid tenant_id FK
      uuid document_id FK
      int chunk_index
      text content
      vector_384 embedding
      string content_hash
    }
    ML_MODELS {
      uuid id PK
      uuid tenant_id FK
      string task_type
      string version
      string status
      string artifact_key
      string training_data_hash
      jsonb metrics
    }
    ML_MODEL_DEPLOYMENTS {
      uuid tenant_id PK, FK
      string task_type PK
      uuid model_id FK
    }
    ML_PREDICTIONS {
      uuid id PK
      uuid tenant_id FK
      uuid request_id FK
      uuid model_id FK
      string prediction
      float confidence
      jsonb features_summary
    }
    LLM_ANALYSES {
      uuid id PK
      uuid tenant_id FK
      uuid request_id FK
      string provider_name
      string model_name
      string prompt_version
      jsonb result_json
    }
```

Knowledge documents and chunks use tenant-aware foreign keys. Model deployment uses
`(tenant_id, task_type)` as its primary key and a composite `(tenant_id, model_id)` foreign key.
Predictions and analyses bind requests to their tenant. The three additive revisions follow the
existing `d3e2f1a4c6b8` head; see [Architecture](./ARCHITECTURE.md) for revision and downgrade
notes. The HNSW vector index accelerates cosine search; the query still applies the tenant filter.

## Modules 7-11 additions

```mermaid
erDiagram
    TENANTS ||--o{ AUDIT_LOGS : owns
    TENANTS ||--o{ VERIFIED_FEEDBACK : owns
    BUSINESS_REQUESTS ||--o| VERIFIED_FEEDBACK : labeled_by
    TENANTS ||--o{ MODEL_DATASETS : snapshots
    TENANTS ||--o{ MODEL_TRAINING_JOBS : tracks
    MODEL_DATASETS ||--o{ MODEL_TRAINING_JOBS : trains
    ML_MODELS ||--o| MODEL_PROMOTION_APPROVALS : reviewed_by
    MODEL_DATASETS ||--o{ MODEL_PROMOTION_APPROVALS : evaluated_from
    ML_MODELS ||--o{ MODEL_DRIFT_REPORTS : monitored_by
    BUSINESS_REQUESTS ||--o{ DECISIONS : evaluated
    BUSINESS_REQUESTS ||--o{ APPROVAL_TASKS : reviewed
    BUSINESS_REQUESTS ||--o{ AUTOMATION_ACTIONS : executed
```

Audit logs include tenant and typed lifecycle references plus redacted metadata. Module 11 adds verified feedback, immutable dataset snapshots, promotion approvals, training jobs and drift reports. Model evaluation and promotion are tenant scoped. See the ORM entities and the Module 10/11 Alembic revisions for exact constraints. This ERD is a scope diagram and omits pre-existing Module 1-3 entities and some composite foreign-key details.

The schema lineage now extends through the additive Modules 10 and 11 revisions after the Modules 7-9 head. Use `alembic history` on the checkout for the exact full lineage; migrations are forward-only where audit immutability cannot be safely reversed.
