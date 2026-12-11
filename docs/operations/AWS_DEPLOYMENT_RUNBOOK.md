# AWS Deployment Preparation Runbook

## Authorization boundary

No AWS resources are deployed. The following commands are templates and must not be run until the account, approved region, IaC review, and explicit billable-resource authorization are confirmed. `us-east-1` is a planning assumption only.

## Intended IaC pipeline (not yet authored)

Terraform has not yet been added. After IaC is authored and reviewed:

```sh
export AWS_REGION=us-east-1
aws sts get-caller-identity
terraform -chdir=infra/terraform init
terraform -chdir=infra/terraform validate
terraform -chdir=infra/terraform plan -var-file=environments/staging.tfvars -out=staging.plan
terraform -chdir=infra/terraform show staging.plan
```

Do not run `terraform apply` until the exact plan, account, region, monthly cost, IAM scope, network boundaries, migration/backup plan, rollback, and user authorization are recorded.

## Application S3 configuration

The application includes an optional Boto3 adapter for knowledge-document bytes. It uses the AWS SDK credential chain, so ECS should provide credentials through its task role; do not add access keys to `.env`, task-definition literals, or source code.

For a deployment with an encrypted private S3 bucket, set these non-secret application settings in the ECS task definition:

```text
KNOWLEDGE_STORAGE_BACKEND=s3
KNOWLEDGE_S3_BUCKET=<approved-bucket-name>
KNOWLEDGE_S3_PREFIX=enterprise-ai
KNOWLEDGE_S3_REGION=<approved-region>
```

The bucket policy and task role must scope `s3:PutObject` and `s3:DeleteObject` to `arn:aws:s3:::<approved-bucket-name>/enterprise-ai/tenants/*/knowledge/*`. Configure default SSE-KMS encryption, Block Public Access, versioning, access logging, and lifecycle/retention before enabling this setting. The adapter does not read objects or manage bucket policy. ML model artifacts still use local filesystem paths and need a durable-storage adapter before a horizontally scaled ECS deployment.

The SDK is pinned in the production dependency lock. Boto3 uses the standard AWS credential provider chain and supports ECS task-role credentials; consult the [Boto3 credentials guide](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html) and [S3 `put_object` reference](https://docs.aws.amazon.com/boto3/latest/reference/services/s3/client/put_object.html).

## Release sequence after authorization

1. Build and scan the production image; push immutable tag to ECR.
2. Provision reviewed networking, ECR, encrypted S3, Secrets Manager, RDS, ECS, ALB, ACM/DNS, CloudWatch and alarms using IaC.
3. Configure runtime secrets through Secrets Manager references; never pass secret literals in shell history or task definitions.
4. Take an RDS snapshot and verify backup/PITR is enabled.
5. Run one migration task using the migration database principal; verify Alembic head.
6. Deploy ECS service; validate TLS, readiness, logs, tenant isolation, document access and monitored egress.
7. Exercise staged purchase flow with synthetic tenants; verify audit and mock-only automation.
8. Verify alarm delivery, restore drill, and image rollback. Record evidence and cost observations.

## Rollback

If task health fails, stop promotion and use ECS deployment circuit breaker/previous immutable image after confirming schema compatibility. For data/schema failure, pause writes, preserve logs, and follow the approved RDS restore/forward-fix plan. Do not assume restoring an older container reverses schema changes.
