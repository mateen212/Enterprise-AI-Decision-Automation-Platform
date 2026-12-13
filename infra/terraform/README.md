# Terraform AWS deployment source

This directory contains **unapplied** Terraform for a single demonstration environment. No AWS account was queried, and no AWS resource was created or changed during this work.

## Topology and boundaries

- Route 53 and ACM serve a caller-owned DNS name through an HTTPS ALB.
- ECS Fargate tasks run in public subnets with public IPs so this cost-constrained design does not need a NAT Gateway. The task security group accepts inbound traffic only from the ALB and permits HTTPS egress plus PostgreSQL to the database security group. Public addresses add cost and do not make the task port publicly reachable through the configured security group.
- RDS PostgreSQL 17 is single-AZ, encrypted, private, SSL-required, deletion-protected, and configured for automated backups. The selected engine minor version must be confirmed in the selected region. The RDS migration role runs Alembic and creates a separate restricted application role. The API task does not receive the RDS-managed migration password.
- The private, versioned S3 bucket stores tenant-prefixed knowledge documents and model artifacts. ECS uses task-role credentials; no access keys are placed in source or task literals. Default encryption is SSE-S3. Set retention and recovery policy before real customer use.
- ECS secrets arrive from Secrets Manager references. Three secret values must be created by the operator before starting the API: a generated 64-hex JWT key, a private one-time bootstrap token, and JSON with `username`/`password` for the restricted database role. Do not put secret values in `terraform.tfvars`, source, or terminal command history.
- CloudWatch logs have 30-day retention. CPU alarms send to an SNS email subscription; the recipient must confirm the subscription. AWS Budgets sends actual/forecasted spend notifications but does not cap or stop charges.
- Bedrock is optional. Before planning, choose an account-enabled model or inference profile in the selected region and enter its identifier plus exact corresponding invoke ARN(s). The task IAM policy allows only those ARNs. Bedrock inference is usage-billed and excluded from the baseline estimate.

## Files

- `main.tf`: VPC, subnet routes, security groups, ECR, S3, RDS, ECS, IAM, HTTPS, logs, alarms, and budget.
- `variables.tf`: account-specific decisions and validations.
- `outputs.tf`: non-secret endpoints and secret ARNs.
- `versions.tf`: Terraform and AWS provider constraints.
- `terraform.tfvars.example`: safe placeholder example only.
- `policies/*.json.tftpl`: task-role S3 prefix and Bedrock model permissions.

## Local checks

`terraform fmt -check -recursive` passed. `terraform validate` was attempted and exited 1 because the required `hashicorp/aws ~> 6.0` provider plugin is unavailable locally. No `terraform init` or provider download was performed. This HCL has not been provider-validated or plan-checked and requires an independent Terraform review before any cloud action. To validate in a controlled operator environment, run `terraform -chdir=infra/terraform init` followed by `terraform -chdir=infra/terraform validate`; this repository deliberately has no provider lock file yet.

`terraform init`, `plan`, and especially `apply` are operator actions. `apply` creates billable resources and public DNS/TLS endpoints. The configuration sets `desired_count = 0` by default; the RDS instance, ALB, VPC public IPs, secrets, logs, and other resources can still incur cost while the service is stopped. The database and bucket have deletion protections; clean-up requires a separately reviewed removal plan and verified backup.

See [`docs/deployment/AWS_DEPLOYMENT_GUIDE.md`](../../docs/deployment/AWS_DEPLOYMENT_GUIDE.md) before proceeding. The estimate is in [`docs/deployment/COST_ESTIMATION.md`](../../docs/deployment/COST_ESTIMATION.md).
