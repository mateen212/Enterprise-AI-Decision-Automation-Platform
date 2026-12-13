# 02. Data Architecture

## Storage

PostgreSQL is the transactional store. The schema is advanced through Alembic revisions; pgvector supports tenant-filtered knowledge retrieval. SQLAlchemy models live under `backend/app/models/`. Request, workflow, decision, approval, automation, prediction, analysis, audit, feedback, dataset, promotion, job, and drift records use tenant identifiers and tenant-aware relations where implemented.

## Data ownership and flow

Purchase request payload is accepted and canonicalized at intake. Workflow and evidence records reference tenant/request IDs. Module 8 stores policy version, decision authority, evidence references, and request payload hash; Module 9 verifies the hash and current authorization before the mock action. Module 11 feedback references a terminal request; immutable dataset snapshots store allowlisted feature values, labels, time-ordered split, and canonical SHA-256 hash.

Audit records carry typed linkage columns and redacted metadata. A PostgreSQL trigger blocks ordinary UPDATE/DELETE operations. This does not defend against database owners, superusers, backup rewriting, or host compromise. Operational backups and off-host retention are deployment responsibilities.

## Isolation and retention

Queries should include tenant predicates; tenant-scoped APIs derive the tenant from authentication. Do not assume a UUID alone is an access boundary. Database isolation is enforced in application code and constraints rather than PostgreSQL row-level security. Knowledge documents and model artifacts have local and optional S3 storage adapters with tenant-prefixed keys; mocked S3 tests cover read/write/delete/metadata and checksum paths, but no AWS object has been accessed. Retention, legal hold, version recovery, and tenant deletion orchestration are not complete platform policies.

## Migration discipline

The current chain through Modules 10–11 is the only schema history used by this checkout. Apply migrations only to disposable copies during tests or after separate deployment approval. Validate every upgrade from supported predecessor revisions, inspect constraints/backfills, and rehearse against a disposable clone with representative data. Never use the persistent development database as a test target.

## Logical flow and classification

```mermaid
flowchart LR
  SRC[Request / import source] --> R[Business request]
  R --> WF[Workflow and request events]
  WF --> EV[ML prediction + retrieval + LLM analysis]
  EV --> DEC[Decision + approval]
  DEC --> ACT[Mock automation action]
  R --> FB[Verified feedback]
  FB --> DS[Hashed dataset snapshot]
  DS --> CAND[Candidate model + evaluation]
  CAND --> PROM[Promotion approval]
  R --> AUD[Audit linkage]
  WF --> AUD
  DEC --> AUD
  ACT --> AUD
```

The database schema includes JSON/JSONB for request-specific payload, evidence snapshots, evaluation results, metadata, and dataset snapshot splits. Stable authorization identifiers, tenant relations, workflow state, action status, model version, hashes, and timestamps remain typed columns. Knowledge text and 384-dimensional embeddings live in PostgreSQL/pgvector. Source files and model artifacts use local storage in development or the optional tenant-scoped S3 adapters when configured. The S3 path is unit-tested with fake clients only and has not been runtime-verified in AWS.

Treat credentials and access tokens as secrets (not stored in business/audit JSON); request content, policy documents, verified labels, and vendor/employee details as confidential tenant data; model artifacts and evaluation records as restricted; and operational health/aggregate counts as internal. At-rest encryption, TLS, and backup encryption depend on deployment configuration; local development is not a compliance guarantee. APIs derive tenant from authenticated identity and include tenant predicates. There is no DB RLS.

## Lineage, retention, and recovery

Lineage links request -> workflow -> evidence -> decision/approval -> automation and verified feedback -> dataset hash -> candidate evaluation -> promotion/activation. Historical prediction and decision records remain tenant scoped after model change. Feedback snapshot JSON creates a retained copy of training features; set retention and deletion rules before production. Existing local document/model directories have no scheduled retention or object lifecycle.

Local database persistence is configured by Compose. The unapplied Terraform design uses private single-AZ RDS, encrypted automated backups and tenant-scoped versioned S3; these are source configuration, not deployed controls. RPO/RTO values are not specified and must be defined by the owner. A disposable PostgreSQL 17 + pgvector database was migrated from empty through head `d2471c9e83aa` for this acceptance run; the persistent development database was not changed. Migration lineage is in Alembic; the audit migration has no downgrade.
