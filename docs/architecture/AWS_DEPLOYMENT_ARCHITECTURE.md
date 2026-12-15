# AWS deployment architecture

**State:** Terraform source exists in `infra/terraform/`. Local provider-backed validation passed on 2026-12-13 with AWS provider 6.75.0; no AWS identity was queried and no resources were created, changed, or uploaded. Account-specific planning, peer review, and deployment remain operator tasks.

## Topology in this repository

```mermaid
flowchart LR
  User[Browser] --> DNS[Route 53] --> TLS[ACM HTTPS] --> ALB[Public ALB]
  subgraph VPC
    ALB --> API[ECS Fargate API in public subnets]
    API --> DB[(Private RDS PostgreSQL 17 + pgvector)]
    API --> S3[(Private versioned S3)]
    API --> SM[Secrets Manager via task definition]
    API --> CW[CloudWatch logs and alarms]
    API --> BR[Bedrock Converse, optional]
    ECR[Private ECR image] --> API
  end
```

The Terraform example has two public and two private subnets. RDS uses private subnets and a security group that accepts PostgreSQL only from the application security group. The ALB accepts public 80/443 and redirects 80 to HTTPS. Fargate tasks currently use public subnets and public IPs to avoid a NAT Gateway; their inbound security group permits port 8000 only from the ALB. App egress allows TLS to external endpoints and PostgreSQL to RDS. This is a demonstration cost trade-off, not the recommended production-private-subnet pattern; outbound allowlisting, VPC endpoints/NAT, and ingress restrictions require a security design review.

## Why these AWS services

| Service | Role | Alternative and trade-off |
|---|---|---|
| ECS Fargate | Run the existing container without managing EC2 hosts; a one-off task runs migrations. | EC2 can be cheaper at steady utilization but creates host patching/capacity work. EKS adds an orchestration plane this single modular monolith does not need. |
| RDS PostgreSQL | Managed transactional source of truth and pgvector extension for policy retrieval. | Self-managed PostgreSQL lowers service cost but moves patching/backup/recovery duties to the operator. A separate vector service adds a second tenant-isolation system. |
| S3 | Durable tenant-prefixed policy-document and model-artifact bytes; versioning supports recovery. | Local task storage is ephemeral and incompatible with scale-out. EFS would add cost/operational coupling for this object workload. |
| ECR | Private immutable container image repository with scan-on-push. | A public image would not be appropriate for deployment. |
| IAM task roles | Temporary SDK credentials for S3 and optional Bedrock model calls. | Static IAM user keys create long-lived credentials and are not used. ECS execution roles separately retrieve task-definition secrets and pull images. |
| Secrets Manager | Three application secrets for DB runtime role, JWT key and one-time bootstrap token, plus the RDS-managed master-user secret. | Parameter Store may cost less but changes secret lifecycle behavior; current Terraform uses Secrets Manager. |
| ALB + ACM + Route 53 | HTTPS browser entry point and DNS. | A single public task IP avoids ALB cost but loses managed TLS/health routing and is not the selected design. |
| CloudWatch + SNS + Budgets | Container logs, CPU alarms with email notification, and spend alerts. | A third-party monitoring stack adds integration and cost; this plan's monitoring is only basic. |
| Bedrock (optional) | AWS-hosted model inference via Converse. | Ollama is local-only unless separately hosted on a private reachable service. A different hosted provider requires new provider/security review. |

## Application integration and data flow

- `backend/app/knowledge/storage.py` implements local and S3 document upload/read/metadata/delete. Document API downloads are tenant-scoped and admin-only.
- `backend/app/ml/artifact_storage.py` implements local and S3 model artifact reads/writes/deletes. `backend/app/ml/service.py` verifies the persisted SHA-256 immediately before deserialization and inference.
- Both adapters use Boto3's credential chain and opaque tenant UUID prefixes. Terraform's task role is scoped to `<bucket>/<prefix>/tenants/*`; bucket public access is blocked, versioning is on, HTTPS is enforced, and default encryption is SSE-S3.
- `backend/app/llm/provider.py` supplies Ollama and Bedrock adapters. `backend/app/llm/service.py` validates structured output and citations. Their output is advisory; deterministic policy, roles, human review, and automation authorization remain authoritative.
- `backend/app/scripts/migrate_and_provision_runtime_role.py` is intended for a one-off ECS migration task. It runs Alembic and grants application DML permissions to a distinct runtime DB role. The web task does not receive RDS master credentials.

## Reliability and security limits

- Application tenant filters are enforced in SQLAlchemy/services. PostgreSQL RLS is absent; do not claim database-enforced tenant isolation.
- Production API and migration tasks use `sslmode=verify-full` and the official RDS global CA bundle baked into `backend/Dockerfile.production`. Configuration verifies a readable CA path and rejects weaker production PostgreSQL modes. No actual RDS TLS handshake has been tested; use the RDS DNS endpoint and verify certificate and hostname in the target account.
- The database is single-AZ with seven-day automated backup retention and deletion protection. No cloud restore rehearsal was run. The S3 bucket is versioned and has deletion protection; a documented retention/lifecycle plan is still needed.
- There is no NAT Gateway, WAF, private ECS subnet egress, ALB access log bucket, rate-limiting service, or RLS. Task public IPv4, ALB/LCU, logs, backup, transfer and Bedrock token charges can exceed the nominal USD 100 alert budget.
- Terraform currently uses local state and has been provider-validated but not planned/applied. Applying creates public DNS/TLS and billable infrastructure. Use encrypted remote state/locking for team use and review a current regional price calculator result.
- `desired_count` defaults to 0, but RDS/ALB and networking can still charge. The alert budget does not cap spend.
- Purchase-order and all other external business-system actions remain mock-only. No email/ERP/HR/finance/ticketing system is invoked.
- No Airflow or agent orchestration service is deployed. Current workflows use explicit API/service stages; do not add Airflow simply because it is installed locally.

## Deployment sequence

The operator guide contains exact manual prerequisites, secret handling, image build/push, migration task, admin bootstrap, AI configuration, health checks, rollback and recovery steps: [`docs/deployment/AWS_DEPLOYMENT_GUIDE.md`](../deployment/AWS_DEPLOYMENT_GUIDE.md). Cost assumptions are in [`docs/deployment/COST_ESTIMATION.md`](../deployment/COST_ESTIMATION.md). Terraform source and IAM templates are in `infra/terraform/`.

AWS documentation checked 2026-12-13: [RDS PostgreSQL extension matrix](https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-extensions.html), [ECS task roles](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-iam-roles.html), [Bedrock Converse](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html), and [AWS pricing calculator](https://calculator.aws/).
