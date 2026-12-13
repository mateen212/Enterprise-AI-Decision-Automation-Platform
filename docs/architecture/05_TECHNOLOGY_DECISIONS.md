# 05. Technology Decisions

This document summarizes choices; the individual records in `docs/decisions/` contain context and consequences.

| Concern | Decision | Reason / consequence |
|---|---|---|
| Application shape | FastAPI modular monolith | Keeps the initial vertical slice deployable as one service; scale boundaries are not proven. |
| Relational store | PostgreSQL + SQLAlchemy + Alembic | Transactional constraints and migration lineage; PostgreSQL is required for pgvector tests. |
| Retrieval | pgvector + local sentence-transformers | Tenant-filtered retrieval without hosted text transfer; model download/cache requires operations. |
| LLM provider | Adapter interface with local Ollama and AWS Bedrock Converse implementations | Keeps provider boundary replaceable; actual inference depends on configured model availability, IAM and provider approvals. Neither provider was live-invoked in the latest verification. |
| Decision | Deterministic tenant policy service | Explainable authority and human-review rules; AI outputs are evidence only. |
| Model lifecycle | Candidate, independent approval, explicit activation | Reduces unreviewed rollout; current evaluation thresholds need business validation. |
| Local/cloud | Compose for local; unapplied ECS/RDS Terraform for AWS; Boto3 for S3 knowledge and model artifacts | Both storage adapters use tenant-prefixed keys and IAM task roles. Mock-client tests exist; there is no AWS runtime/deployment evidence. |
| Audit/monitoring | DB audit records + request metrics | Useful initial evidence; database audit is not independently immutable and metrics are in-memory. |

No choice implies production readiness. ADRs record trade-offs and unresolved work.

## Alternatives and operational evidence

| Decision area | Selected / current state | Alternatives and why deferred | Development and AWS consequences |
|---|---|---|---|
| API framework | FastAPI; implemented routes/services use typed request/response validation and dependency injection. | Django offers integrated admin/ORM and broader batteries; not selected because the current API is already FastAPI and the vertical slice is API-centered. | Lightweight local container; AWS runs as one ECS service. |
| Relational DB | PostgreSQL; used by migrations and integration tests. | MySQL is a viable relational store but does not match the current pgvector feature path/schema. | Local Docker requires a Postgres image; RDS engine/extension version must be checked. |
| Vector search | pgvector; existing tenant-filtered vector queries use it. | Separate vector DB may isolate scale but adds service, network, backup, and tenant-consistency operations not justified at current scale. | One local DB; RDS compatibility and index/query scale are deployment gates. |
| Structured ML | scikit-learn LogisticRegression + DictVectorizer; existing prediction and training code. | PyTorch/TensorFlow and deep learning add resource, artifact, and governance complexity without evidence of need. | CPU-friendly local baseline; ECS CPU or a separate managed inference service if measured demand grows. |
| LLM | Ollama is for local development; Bedrock adapter is available for an approved AWS environment. | Self-hosting offers control but adds GPU/operations burden; other hosted APIs introduce separate privacy, cost, region and networking decisions. | Provider selection is configurable. No live Bedrock inference or production provider approval is claimed. |
| Orchestration | Explicit bounded service state machine in Module 7. | LangGraph could help with complex branching/tool graphs but would add dependency/runtime state now. | No worker service locally; longer jobs should move to durable queue/worker when required. |
| Dashboard | Same-origin static vanilla JS served by FastAPI. | Streamlit is quick for data demos; Vue supports larger UX but requires a separate build/toolchain. Retaining the existing UI avoids a framework migration. | No Node build for current UI; API serves static files in local and proposed ECS image. |
| Containers | Docker Compose for local development. | Kubernetes introduces cluster operations and cost with no measured multi-service need. | Laptop-friendly service set; AWS proposal uses ECS/Fargate rather than EKS. |
| Model registry | Lightweight relational tables + local/S3 artifact adapters and checksum verification. | MLflow adds run tracking/UI/artifact service; deferred until experiment collaboration needs justify it. | AWS durability depends on configured S3 and backups; live storage is not verified. |
| AWS SDK | Boto3 pinned for optional S3 knowledge/document and model artifact storage. | AWS SDK for Python v4 is a developer preview; Terraform/CDK could provision resources separately. | ECS task-role credentials are intended; the adapter never accepts or stores static AWS keys. |
| Monitoring | Structured logs, health endpoints, bounded in-memory HTTP metrics. | Prometheus/Grafana and OpenTelemetry provide richer durable telemetry but add services, labels/traces governance, and operations. CloudWatch is proposed for AWS. | Minimal laptop footprint; in-process counters are not durable; use central backend before production. |

Evidence means current repository implementation and existing focused tests, not a benchmark. Costs depend on workload/region and are described only by drivers in the AWS and monitoring documents.
