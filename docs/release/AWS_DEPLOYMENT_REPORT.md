# AWS Deployment Preparation Report

**Status:** prepared locally; not deployed.
**Review date:** 2026-12-13 (Asia/Karachi)

## Evidence from this continuation

- `infra/terraform/` now contains formatted, unapplied Terraform source for VPC/subnets/security groups, ECR, versioned private S3, single-AZ RDS PostgreSQL, ECS/Fargate application and migration tasks, IAM roles/policies, Secrets Manager references, ALB/ACM/Route 53, CloudWatch/SNS alerts, and an AWS Budget. It has not been initialized, provider-validated, plan-checked, or applied. No AWS account/API was accessed.
- `backend/app/knowledge/storage.py` implements local and S3 object upload/read/metadata/delete. `backend/app/ml/artifact_storage.py` provides tenant-scoped model artifact storage. Fake-client tests passed; AWS runtime behavior is unverified.
- `backend/app/llm/provider.py` implements an optional Bedrock Converse adapter. Unit tests use mocks; no model was invoked and no inference cost was incurred.
- `scripts/aws/build-production-image.sh` builds a local `linux/amd64` image; embedding-model acquisition is explicit opt-in. `scripts/aws/push-image-to-ecr.sh` is an operator-only upload script with an account match and interactive confirmation; it was not run.
- The migration task script applies Alembic and provisions a restricted runtime database role. The same script completed against the disposable PostgreSQL test environment; this is not evidence of AWS/RDS operation.
- Terraform formatting, JavaScript syntax, shell syntax, and `git diff --check` passed. Compose configuration validation is recorded in `docs/testing/ACCEPTANCE_TEST_REPORT.md`. On 2026-12-13, `terraform -chdir=infra/terraform validate` was attempted and exited 1 because `hashicorp/aws ~> 6.0` was unavailable locally. No `terraform init`, provider download, plan, or AWS call was performed.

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

## Verification continuation — 2026-12-13

- Current source is on `main` at `6432f85bb3d95373b6f49497ff83503a959a2c59` at the start of this continuation. Terraform contains eight files: `main.tf`, `variables.tf`, `outputs.tf`, `versions.tf`, `terraform.tfvars.example`, `README.md`, `policies/bedrock-invoke.json.tftpl`, and `policies/tenant-object-storage.json.tftpl`.
- `terraform fmt -check -recursive infra/terraform` passed. Provider-backed `validate` did not: exit code 1, missing local `registry.terraform.io/hashicorp/aws` provider. No provider lock file or project-local provider plugin is present. No init/plan was attempted.
- Review found that the application’s Bedrock `/status` path calls `GetFoundationModel` and falls back to `GetInferenceProfile`, while the task policy originally allowed only `InvokeModel`. The local policy template now grants both read-only status actions alongside invocation, all scoped to the configured exact model/profile ARNs. A focused source test was added. This is not AWS IAM runtime verification.
- The deployment guide’s `/health/live` check was incorrect; the application exposes `/health` and `/health/ready`. The guide now uses the implemented health routes.
- S3 object keys used by both document and model-artifact adapters match the configured `enterprise-ai/tenants/*` task-role resource scope; their current operations require object-level Get/Put/Delete but do not list the bucket. Bucket public access is blocked, SSE-S3 is enabled, and versioning is enabled.
- Remaining deployment gates include provider-backed validation/plan, region and account-specific service availability, Bedrock model entitlement and exact ARN confirmation, SNS subscription confirmation, image build/push, migration rehearsal against the target RDS version, a certificate-verifying DB TLS mode, private task networking/controlled egress review, and backup/restore testing. The current ECS service design uses public-subnet tasks with public IPs and broad outbound TCP/443; this is a cost-constrained demo tradeoff, not production network hardening.
- The currently documented estimate is roughly USD 80–120/month in `us-east-1` for one continuously running 0.5-vCPU/2-GiB Fargate task, single-AZ `db.t4g.small` with 20 GiB, ALB, three public IPv4 addresses, three secrets, and modest storage/logging. It excludes Bedrock tokens, taxes, WAF, multi-AZ, unusually high transfer/logging, and account-specific differences. The USD 100 budget only sends alerts; it is not a cap. Recalculate in AWS Pricing Calculator with the chosen account, region, model, expected runtime, storage, and traffic before provisioning.
- The live Chromium workspace was signed out and the user could not sign in during this review. Updated dialogs and workflow action controls therefore remain browser-unverified. No browser-side writes, AWS operations, uploads, database changes, commits, or pushes occurred.
