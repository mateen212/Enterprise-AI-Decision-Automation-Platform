# AWS Deployment Preparation Report

**Status:** prepared locally; not deployed.
**Review date:** 2026-12-13 (Asia/Karachi)

## Evidence from this continuation

- `infra/terraform/` now contains formatted, unapplied Terraform source for VPC/subnets/security groups, ECR, versioned private S3, single-AZ RDS PostgreSQL, ECS/Fargate application and migration tasks, IAM roles/policies, Secrets Manager references, ALB/ACM/Route 53, CloudWatch/SNS alerts, and an AWS Budget. It has not been initialized, provider-validated, plan-checked, or applied. No AWS account/API was accessed.
- `backend/app/knowledge/storage.py` implements local and S3 object upload/read/metadata/delete. `backend/app/ml/artifact_storage.py` provides tenant-scoped model artifact storage. Fake-client tests passed; AWS runtime behavior is unverified.
- `backend/app/llm/provider.py` implements an optional Bedrock Converse adapter. Unit tests use mocks; no model was invoked and no inference cost was incurred.
- `scripts/aws/build-production-image.sh` builds a local `linux/amd64` image; embedding-model acquisition is explicit opt-in. `scripts/aws/push-image-to-ecr.sh` is an operator-only upload script with an account match and interactive confirmation; it was not run.
- The migration task script applies Alembic and provisions a restricted runtime database role. The same script completed against the disposable PostgreSQL test environment; this is not evidence of AWS/RDS operation.
- Terraform formatting, JavaScript syntax, shell syntax, and `git diff --check` passed. Compose configuration validation is recorded in `docs/testing/ACCEPTANCE_TEST_REPORT.md`. Terraform provider-backed validation was not run because the provider was not locally available; no provider download was attempted.

## Architecture and cost

The candidate is ECS/Fargate, private single-AZ RDS PostgreSQL with pgvector, tenant-prefixed S3, Secrets Manager, ECR, HTTPS ALB/ACM/Route 53, CloudWatch, SNS, and a Budget alert. The demo configuration avoids NAT cost by assigning public addresses to Fargate tasks in public subnets; the task port remains reachable only from the ALB security group, while RDS stays private. This trades network exposure for cost and is not a production network recommendation.

The `us-east-1` screening estimate is roughly **USD 80–120/month** under the stated light-use assumptions, before Bedrock tokens, taxes, unusual transfer/logging, or additional backup costs. The configured budget only emails alerts; it cannot cap spending. See [`../deployment/COST_ESTIMATION.md`](../deployment/COST_ESTIMATION.md).

## Unverified release gates

- No account, region, hosted zone, quotas, Bedrock availability, or final cost calculator values were checked.
- No AWS resources were created, changed, deployed, or uploaded. No AWS credentials were inspected.
- No AWS S3, IAM, Bedrock, RDS, ECS, ALB, backup/restore, rollback, or alarm delivery was runtime-tested.
- Terraform has not passed `terraform validate` or `plan`; an independent review is required before any apply.
- Current Terraform configures `DATABASE_SSLMODE=require`, which encrypts DB traffic without verifying the server certificate/hostname. Change to `verify-full` with the maintained RDS CA bundle before real customer data.
- No PostgreSQL RLS, WAF, NAT/private app subnets, rate limiting, production identity federation, tested restore, or production integration is provided by this demo configuration.

## Operator sequence

Use [`../deployment/AWS_DEPLOYMENT_GUIDE.md`](../deployment/AWS_DEPLOYMENT_GUIDE.md) for the staged operator process. It includes SSO, Terraform plan review, secret creation, image build/upload, one-off migration/runtime-role provisioning, first administrator bootstrap, provider configuration, readiness checks, rollback, backup and cleanup. The guide is not an authorization to provision; apply/upload/deploy commands are deliberately left for the owner.

**Verdict:** deployment preparation artifacts exist locally. Deployment and production verification remain **NOT VERIFIED**. Do not treat this report as production approval.
