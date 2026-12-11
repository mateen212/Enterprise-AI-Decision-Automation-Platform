# 05. Technology Decisions

This document summarizes choices; the individual records in `docs/decisions/` contain context and consequences.

| Concern | Decision | Reason / consequence |
|---|---|---|
| Application shape | FastAPI modular monolith | Keeps the initial vertical slice deployable as one service; scale boundaries are not proven. |
| Relational store | PostgreSQL + SQLAlchemy + Alembic | Transactional constraints and migration lineage; PostgreSQL is required for pgvector tests. |
| Retrieval | pgvector + local sentence-transformers | Tenant-filtered retrieval without hosted text transfer; model download/cache requires operations. |
| LLM provider | Adapter interface with local Ollama implementation | Keeps provider boundary replaceable; current implementation depends on local model availability. |
| Decision | Deterministic tenant policy service | Explainable authority and human-review rules; AI outputs are evidence only. |
| Model lifecycle | Candidate, independent approval, explicit activation | Reduces unreviewed rollout; current evaluation thresholds need business validation. |
| Local/cloud | Compose for local; ECS/RDS proposed for AWS; Boto3 for S3 knowledge objects | Knowledge documents can use tenant-prefixed S3 object keys. Model artifacts remain local, and no AWS deployment code or live environment exists. |
| Audit/monitoring | DB audit records + request metrics | Useful initial evidence; database audit is not independently immutable and metrics are in-memory. |

No choice implies production readiness. ADRs record trade-offs and unresolved work.

## Alternatives and operational evidence

| Decision area | Selected / current state | Alternatives and why deferred | Development and AWS consequences |
|---|---|---|---|
| API framework | FastAPI; implemented routes/services use typed request/response validation and dependency injection. | Django offers integrated admin/ORM and broader batteries; not selected because the current API is already FastAPI and the vertical slice is API-centered. | Lightweight local container; AWS runs as one ECS service. |
| Relational DB | PostgreSQL; used by migrations and integration tests. | MySQL is a viable relational store but does not match the current pgvector feature path/schema. | Local Docker requires a Postgres image; RDS engine/extension version must be checked. |
| Vector search | pgvector; existing tenant-filtered vector queries use it. | Separate vector DB may isolate scale but adds service, network, backup, and tenant-consistency operations not justified at current scale. | One local DB; RDS compatibility and index/query scale are deployment gates. |
| Structured ML | scikit-learn LogisticRegression + DictVectorizer; existing prediction and training code. | PyTorch/TensorFlow and deep learning add resource, artifact, and governance complexity without evidence of need. | CPU-friendly local baseline; ECS CPU or a separate managed inference service if measured demand grows. |
| LLM | Local Ollama adapter implemented; provider boundary exists. | Hosted APIs/Bedrock offer managed scale but change privacy, token cost, networking, and credentials. | Local host model download/inference; AWS requires self-hosted inference or approved provider, with explicit data controls. |
| Orchestration | Explicit bounded service state machine in Module 7. | LangGraph could help with complex branching/tool graphs but would add dependency/runtime state now. | No worker service locally; longer jobs should move to durable queue/worker when required. |
| Dashboard | Same-origin static vanilla JS served by FastAPI. | Streamlit is quick for data demos; Vue supports larger UX but requires a separate build/toolchain. Neither is justified over the existing empty frontend baseline and simple API UI. | No Node build for current UI; API serves static files in local and proposed ECS image. |
| Containers | Docker Compose for local development. | Kubernetes introduces cluster operations and cost with no measured multi-service need. | Laptop-friendly service set; AWS proposal uses ECS/Fargate rather than EKS. |
| Model registry | Lightweight relational tables + filesystem artifact checksum. | MLflow adds run tracking/UI/artifact service; deferred until experiment collaboration needs justify it. | Easy local use; AWS still needs durable private model-artifact storage and backups. |
| AWS SDK | Boto3 pinned for optional S3 knowledge-document storage. | AWS SDK for Python v4 is a developer preview; Terraform/CDK will provision resources separately. | ECS uses task-role credentials; local developers may use their configured profile. The adapter never accepts or stores static AWS keys. |
| Monitoring | Structured logs, health endpoints, bounded in-memory HTTP metrics. | Prometheus/Grafana and OpenTelemetry provide richer durable telemetry but add services, labels/traces governance, and operations. CloudWatch is proposed for AWS. | Minimal laptop footprint; in-process counters are not durable; use central backend before production. |

Evidence means current repository implementation and existing focused tests, not a benchmark. Costs depend on workload/region and are described only by drivers in the AWS and monitoring documents.
