# AWS Deployment Architecture and Estimate

**Status:** design only; no AWS account or resources were accessed or changed.  
**Research date:** 2026-12-11. **Planning region:** `us-east-1` as a provisional example, not a user-approved region.

## Proposed topology

```mermaid
flowchart LR
  User[Browser] --> DNS[Route 53 + ACM]
  DNS --> ALB[Public ALB / TLS]
  subgraph VPC[Dedicated VPC]
    ALB --> ECS[ECS Fargate API in private subnets]
    ECS --> RDS[(Private RDS PostgreSQL + pgvector)]
    ECS --> S3[(Private versioned S3 documents and model artifacts)]
    ECS --> SM[Secrets Manager via task role]
    ECS --> CW[CloudWatch logs, metrics, alarms]
    ECS --> ECR[ECR image pull]
    ECS --> Egress[Controlled NAT or approved VPC endpoints]
  end
  ECS -. optional provider .-> Bedrock[Bedrock runtime]
```

Use separate development, staging, and production accounts or isolated environments. Place RDS and ECS tasks in private subnets; allow database ingress only from the task security group. Restrict ALB ingress to HTTPS and intended clients. Use ACM TLS, task roles with least privilege, Secrets Manager references, KMS encryption, private S3 buckets, database backups/PITR, CloudWatch retention/alarms, deployment circuit breaker, and an explicit migration task. Consider a VPC endpoint versus NAT after modeling costs. No Terraform/CloudFormation files exist today. Before authoring IaC, decide identity model, public access boundary, region, RPO/RTO, storage retention, egress, and environment topology.

## Compatibility findings

- AWS RDS for PostgreSQL publishes supported extension versions by engine major; its current support matrix includes pgvector for PostgreSQL 17. Confirm the precise minor engine and extension version in the selected region and account before provisioning. [RDS extension matrix](https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-extensions.html)
- Bedrock runtime is offered in `us-east-1`; model availability and inference-profile routing vary by model and region and must be checked for the selected model. [Bedrock regional endpoint availability](https://docs.aws.amazon.com/bedrock/latest/userguide/endpoints-region-availability.html)
- ECS/Fargate, ECR, S3, Secrets Manager, ALB, Route 53, ACM, and CloudWatch are candidate services, not currently configured resources. The application has an optional Boto3 adapter for knowledge-document objects, but it is not yet browser- or AWS-runtime-tested. Model artifacts still use local filesystem storage, and local Ollama is not available to ECS tasks. Add durable model-artifact storage and an approved LLM adapter before deploying the intended production workflow.
- Regional quotas, account service enablement, Route 53 domain control, ACM validation, Bedrock model access and model quotas remain unverified.

## Initial cost model (USD/month, indicative)

Assumptions: `us-east-1`, 730 hours, one Linux/x86 Fargate task at 0.5 vCPU/2 GiB, one single-AZ small burstable RDS PostgreSQL instance with 20 GiB gp storage, one ALB at low traffic, 100 GiB S3 Standard, three Secrets Manager secrets, 10 GiB retained logs, one small NAT path, low transfer, no multi-AZ, no WAF, no paid support, no Bedrock tokens, no taxes, no free-tier credits. Fargate charges vary by requested vCPU/memory/OS/architecture; RDS includes instance-hours, storage, backups and transfer; ALB includes hourly and LCU charges; Secrets Manager is priced per secret and API use. AWS pages describe these dimensions and example ALB/secret charges. [Fargate pricing](https://aws.amazon.com/fargate/pricing/), [RDS pricing](https://aws.amazon.com/rds/postgresql/pricing/), [ALB pricing](https://aws.amazon.com/elasticloadbalancing/pricing/), [Secrets Manager pricing](https://aws.amazon.com/secrets-manager/pricing/), [S3 pricing](https://aws.amazon.com/s3/pricing/), [CloudWatch pricing](https://aws.amazon.com/cloudwatch/pricing/).

| Component | Planning estimate | Main uncertainty |
|---|---:|---|
| Fargate task | $22–$40 | task sizing, CPU architecture, always-on requirement |
| RDS single-AZ + 20 GiB + backup allowance | $20–$55 | instance size, storage class, I/O and backup retention |
| ALB + modest LCU use | $22–$35 | processed bytes, connections, rules |
| NAT/egress | $35–$70 | gateway hours, bytes, model/API traffic |
| S3 100 GiB + requests | $3–$8 | versions, requests, transfer |
| Secrets Manager (3 secrets) | ~$1.20 + API calls | count/rotation/read frequency |
| CloudWatch, Route 53, ECR | $8–$25 | log volume, alarms, image retention, hosted zone |
| Bedrock | usage-based, excluded | selected model, token input/output volume |
| **Indicative total** | **$110–$235/month** | excludes taxes, support, WAF, HA and token inference |

This is a screening estimate, not a quote. A two-AZ pilot with Multi-AZ RDS, two tasks, production retention and monitored egress can be materially higher. Use the [AWS Pricing Calculator](https://calculator.aws/) with actual workload inputs before any resource approval.

## Migration and rollback

Build an immutable ECR image in CI. Back up RDS and verify a restore. Run Alembic as a one-off ECS task using a migration-only role; do not migrate from every API task startup. Keep migrations forward-compatible with the previous app version. Deploy one task to staging, validate readiness and two-tenant authorization, then promote. Roll back the image if health checks fail; database rollback is not assumed—use a forward fix or a verified snapshot restore under incident procedure.

## Current blockers

No IaC, AWS account identity, user-selected region, domain, budget approval, production LLM adapter, model-artifact object storage, RLS, or tested cloud recovery exists. Local two-tenant web acceptance is not yet complete. No deployment is authorized or claimed.
