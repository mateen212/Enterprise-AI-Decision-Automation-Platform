# AWS Deployment Preparation Runbook

## Authorization boundary

No AWS resources are deployed. The following commands are templates and must not be run until the account, approved region, IaC review, and explicit billable-resource authorization are confirmed. `us-east-1` is a planning assumption only.

## Intended IaC pipeline (not yet authored)

After reviewed Terraform is added in a later approved deployment change:

```sh
export AWS_REGION=us-east-1
aws sts get-caller-identity
terraform -chdir=infra/terraform init
terraform -chdir=infra/terraform validate
terraform -chdir=infra/terraform plan -var-file=environments/staging.tfvars -out=staging.plan
terraform -chdir=infra/terraform show staging.plan
```

Do not run `terraform apply` until the exact plan, account, region, monthly cost, IAM scope, network boundaries, migration/backup plan, rollback, and user authorization are recorded.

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
