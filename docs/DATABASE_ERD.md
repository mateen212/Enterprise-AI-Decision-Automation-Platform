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
