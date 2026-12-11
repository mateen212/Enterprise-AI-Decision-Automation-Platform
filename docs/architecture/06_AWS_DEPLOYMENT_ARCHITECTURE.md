# 06. AWS Deployment Architecture (Proposed)

## Status

This is a deployment proposal, not deployed infrastructure. The repository has no Terraform/CloudFormation implementation and no production account configuration. Do not apply resources based on this document alone.

## Candidate topology

- Route 53 and ACM provide DNS and TLS for an Application Load Balancer.
- ECS/Fargate runs the API in private subnets; ALB ingress is restricted to approved client ranges or an upstream identity layer.
- RDS for PostgreSQL is private, encrypted, backed up, and configured with a compatible PostgreSQL/pgvector engine version.
- Secrets Manager or Parameter Store supplies runtime secrets. IAM task roles have least privilege.
- NAT or controlled egress is limited to approved dependencies. Prefer prebuilt/cached model assets or a separately governed inference endpoint.
- CloudWatch receives application logs and infrastructure metrics with retention and alarms. Backups and recovery are tested.

## Design gates

Validate RDS engine, pgvector extension, migration support, connection pool limits, multi-AZ and backup requirements, model artifact storage, private egress, identity federation, WAF/rate limits, audit export, retention, and recovery objectives. Knowledge documents support an optional S3 adapter, but model artifacts remain local; both storage paths must be durable and shared before horizontally scaled tasks are used.

AWS references: [RDS PostgreSQL extensions](https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-extensions.html), [ECS outbound networking](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/networking-outbound.html).

## Network and service diagrams

```mermaid
flowchart TB
  Client[Approved clients] --> DNS[Route 53 + ACM TLS]
  DNS --> WAF[Optional AWS WAF]
  WAF --> ALB[Public ALB]
  subgraph VPC
    subgraph Public[Public subnets]
      ALB
      NAT[NAT gateway or controlled egress]
    end
    subgraph Private[Private application subnets]
      ECS[ECS Fargate API tasks]
      CW[CloudWatch logs / alarms]
    end
    subgraph Data[Private data subnets]
      RDS[(RDS PostgreSQL + compatible pgvector)]
      S3[(Private S3, if file/artifact storage is migrated)]
    end
    ECS --> RDS
    ECS --> S3
    ECS --> CW
    ECS --> NAT
  end
  SM[Secrets Manager + KMS] --> ECS
  ECR[Private ECR image] --> ECS
```

The database has no public route or public security-group ingress. API task role grants only required database secret, S3 prefix, KMS, and log permissions. Use separate security groups and narrowly scoped inbound paths. Public ingress should be restricted by approved identity/access controls and WAF/rate limiting as warranted.

## Environments and release

- Local development: Compose API + pgvector database, local filesystem mounts, synthetic/local secrets.
- Demo: isolated non-production account/VPC, synthetic tenant data, small bounded capacity, no production credentials.
- Staging: production-like private network, representative but sanitized data, restore/migration and rollback rehearsal, explicit release approval.
- Production: multi-AZ RDS where required, encrypted backups, monitored ECS service, least-privilege IAM, centralized audit/log retention, manual release/migration gate.

CI builds and tests against disposable services, scans dependencies/images, publishes immutable ECR image after review; a human-approved release promotes an image. Database migrations are a separately approved deployment step with backup and rollback/forward-fix plan. Container rollback does not imply schema rollback. The app currently stores documents/artifacts on local volumes, so ECS horizontal scaling is unsafe until moved to durable tenant-aware storage or a deliberate shared filesystem design.

## Storage, identity, resilience, and scaling

Use S3 with encryption, restrictive bucket policy, versioning/lifecycle, and tenant-safe keys. An optional Boto3 adapter now supports knowledge-document writes and cleanup when `KNOWLEDGE_STORAGE_BACKEND=s3`; the ECS task role must be scoped to the intended bucket prefix. Model artifacts still use local filesystem storage, so ECS horizontal scaling remains unsafe until they have durable shared storage. Secrets Manager plus KMS supplies secret values; task roles avoid static AWS credentials. AWS Backup/RDS automated backups and point-in-time recovery need restore rehearsals. Configure ALB health check, ECS deployment circuit breaker, rolling deployment, and previous image rollback. Add RDS connection pooling/proxy if measurements require it. Scale ECS on CPU/memory/request load; scale database vertically/read replicas only after query measurement. Define RPO/RTO and availability targets before sizing.

## Failure behavior

- LLM outage: request evidence step fails or needs review; deterministic policy must not infer approval from absence.
- Database outage: readiness returns failure and writes stop; recover from tested backup/PITR.
- Worker crash: no dedicated worker is present; future queued work must use durable messages, idempotent handlers, and dead-letter review.
- Deployment failure: ECS circuit breaker/health rollback to prior image; use forward migration compatibility.
- Candidate model fails evaluation: keep it rejected/unapproved; current production pointer remains unchanged.
- External integration timeout: current adapter is mock-only; any future live connector must persist uncertain outcomes and support idempotent reconciliation.

## Cost drivers and controls

No exact estimate is made without region, hours, availability, request volume, retention, storage, and model choice. Drivers include Fargate vCPU/memory/runtime, RDS class/storage/IO/backups, S3 storage/requests, NAT/data transfer, CloudWatch ingestion/retention, optional Bedrock/input-output tokens, and backup retention. Control with budgets and alerts, right-sized non-production schedules, lifecycle policies, log sampling/retention, request/token limits, private endpoints where economic, and measured autoscaling. Compare region-specific prices using AWS pricing pages and calculator before approval.
