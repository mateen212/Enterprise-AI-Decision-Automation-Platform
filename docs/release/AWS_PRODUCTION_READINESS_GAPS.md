# AWS Production Readiness Gaps

**Review date:** 2026-12-11  
**Deployment status:** proposed only; no AWS resources were created or contacted.

The repository's AWS architecture is a design proposal, not deployment evidence. Before implementation, the service owner and security/operations owners need to decide and validate the following against workload and data-residency requirements:

- **Compute/network:** ECS/Fargate task sizing, private subnets, ingress path, egress allowlists, service discovery, health checks, and deployment/rollback strategy.
- **Database:** RDS PostgreSQL version and pgvector compatibility, private connectivity, TLS, migration job/role, connection pooling, tenant isolation/RLS decision, backup retention, point-in-time recovery, and tested RPO/RTO.
- **Files/models:** replace local filesystem persistence with tenant-scoped S3 access; define encryption keys, lifecycle, versioning, backup/restore, malware/content validation, and artifact provenance.
- **Secrets/identity:** Secrets Manager rotation and IAM task roles; decide identity-provider integration, account recovery, token lifecycle, and authorization provisioning.
- **Observability:** CloudWatch logs/metrics/alarms, retention/redaction, database/provider health, request latency/error budgets, automation unknown/failure alerts, and incident ownership.
- **External model/provider traffic:** approve provider, data processing terms, network egress, residency, timeout/retry limits, and fallback behavior. No LLM or ERP provider is integrated as an AWS service in this repository.
- **Operations/cost:** workload assumptions, scaling thresholds, environment separation, support coverage, recovery exercise, cost budgets, and deployment approvals. No cost estimate is made because sizing/traffic assumptions are absent.

Current application constraints that carry into AWS include absent PostgreSQL RLS, local file/model storage, in-process metrics, incomplete external-action reconciliation, mock-only purchase-order execution, and no demonstrated production backup/restore. The production container build is a local artifact check only; it does not prove AWS compatibility or readiness.
