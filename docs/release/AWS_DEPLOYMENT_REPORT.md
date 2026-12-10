# AWS Deployment Report

## Status

**NOT DEPLOYED.** No AWS account was accessed, no resources were created or modified, and no deployment or cloud database migration occurred.

## Local preparation evidence

- Proposed ECS/Fargate, RDS PostgreSQL/pgvector, S3, Secrets Manager, ECR, ALB/TLS, and CloudWatch topology: `../architecture/AWS_DEPLOYMENT_ARCHITECTURE.md`.
- Screening estimate and assumptions: see that architecture document; current indicative estimate is USD $110–$235/month for a limited single-AZ example, excluding model inference, tax, high availability, and other stated costs. This is not an approved budget or quote.
- Production image build completed locally from `backend/Dockerfile.production`; the image was built, not deployed.
- Deployment preparation commands and migration/rollback notes: `../operations/AWS_DEPLOYMENT_RUNBOOK.md`.

## Approval and release gates

No AWS region, account boundary, domain, public access policy, availability target, workload sizing, identity provider, RPO/RTO, cost budget, IaC implementation, S3 storage adapter, approved production LLM provider, or migration execution plan has been approved and validated. A two-tenant browser acceptance run, cloud backup/restore rehearsal, and deployment rollback rehearsal are also outstanding.

Provisioning billable resources remains gated on explicit owner authorization after the architecture, region, cost, security boundaries, IaC changes, migration plan, and rollback plan are reviewed.
