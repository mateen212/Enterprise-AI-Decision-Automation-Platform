# AWS demonstration deployment guide

**Status:** operator-run instructions only. Terraform was initialized locally with backend initialization disabled, formatted, and provider-validated on 2026-12-15; the tracked lockfile pins AWS provider 6.75.0. No AWS identity was queried and no plan, apply, upload, or cloud resource operation was performed. Manual account-specific review and provisioning remain the operator's action.

## Before starting

This design is a constrained demonstration, not a production SaaS reference architecture. Select the account, region, domain, Bedrock model, data-retention policy, and spending ceiling first. Use a dedicated AWS account or isolated non-production environment. Confirm the selected RDS minor version and `vector` extension in that region. The current AWS extension matrix lists pgvector for PostgreSQL 17, but its version depends on the engine minor release. [RDS extension matrix](https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-extensions.html)

The first plan creates billable and public-facing infrastructure: VPC resources, public IPv4 addresses, an ALB, an RDS instance, S3, Secrets Manager secrets, ECR, CloudWatch, SNS, ACM, DNS records, and a budget. The budget sends alerts; it does not stop spending. The ECS service starts at zero tasks, but the ALB and database can still cost money. Read [`COST_ESTIMATION.md`](COST_ESTIMATION.md) and inspect every plan before applying it.

## 1. Prepare the operator session

Use the account's approved AWS IAM Identity Center profile. Do not paste access keys into a shell command, `.env`, Terraform variables, task definitions, or source files.

```sh
export AWS_PROFILE='<approved-sso-profile>'
export AWS_REGION='us-east-1' # replace with the selected region
aws sso login --profile "$AWS_PROFILE"
aws sts get-caller-identity
```

Verify the returned account and region locally before continuing. Do not share that output publicly.

Install Terraform and Docker Buildx using their official vendor instructions. The repository lockfile records the provider version and checksums. The operator must still initialize Terraform in the reviewed deployment checkout to configure its chosen backend and state location.

## 2. Configure Terraform inputs and review the plan

Create a local, ignored variable file from the safe example. Supply an existing public Route 53 zone, the application hostname, two valid AZs in the selected region, a budget-alert email, a currently supported RDS PostgreSQL minor version, and exact Bedrock model/inference-profile identifiers and ARNs if Bedrock is enabled.

```sh
cp infra/terraform/terraform.tfvars.example infra/terraform/terraform.tfvars
${EDITOR:-vi} infra/terraform/terraform.tfvars
terraform -chdir=infra/terraform fmt -recursive
terraform -chdir=infra/terraform init
terraform -chdir=infra/terraform validate
terraform -chdir=infra/terraform plan -var-file=terraform.tfvars -out=demo.tfplan
terraform -chdir=infra/terraform show demo.tfplan
```

`init` verifies or downloads the locked AWS provider. `plan` may query AWS and the plan contains account-specific infrastructure metadata; keep it private. Confirm the AWS account, region, DNS name, public ingress, IAM policies, engine/pgvector availability, and estimated cost. The sample config starts ECS at zero. **The later `terraform apply` creates billable cloud resources and is not run by this project session.**

The configuration uses local Terraform state. For shared or production work, first configure an encrypted, access-controlled remote state backend with locking and recovery; do not share a local state file. Keep state and plans out of Git.

## 3. Configure database TLS

Production API and migration tasks use `sslmode=verify-full` and `DATABASE_SSLROOTCERT=/app/certs/rds-global-bundle.pem`. The production image downloads and validates the PEM bundle during its build from the official [Amazon RDS trust store](https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem); AWS documents the global and regional bundles in its [RDS TLS certificate guide](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/UsingWithRDS.SSL.html). The global bundle covers commercial AWS regions. Rebuild and redeploy the image when refreshing its trust bundle. For an externally managed bundle, mount it read-only and set `DATABASE_SSLROOTCERT` to its readable path. The application fails startup for production PostgreSQL if the mode is not `verify-full` or the configured CA bundle is missing/unreadable. Use the RDS DNS endpoint so hostname validation can succeed.

Local development keeps its existing local Compose `DATABASE_URL` and default transport behavior; it does not require or use the RDS CA bundle. Do not switch managed database traffic to `require` to bypass CA or endpoint errors.

## 4. Provision after your own review

When you decide to provision, from the same reviewed directory and account:

```sh
terraform -chdir=infra/terraform apply demo.tfplan
terraform -chdir=infra/terraform output
```

The output includes secret ARNs and hostnames, not secret values. The application task count remains zero. The public ALB forwards only HTTPS to the task; HTTP redirects to HTTPS. Fargate tasks have public IPs for egress without a NAT gateway, while the task security group allows ingress only from the ALB and RDS remains private. This saves a NAT gateway charge but increases exposed network surface and public IPv4 cost. Do not weaken the security-group rules to troubleshoot.

## 5. Set secrets without printing them

Terraform intentionally creates Secrets Manager secret containers without values. Before running either ECS task, set:

1. `jwt_secret_arn`: a fresh random 64-character hexadecimal signing key.
2. `platform_bootstrap_secret_arn`: a private, one-time operator token (at least the application's configured minimum); retain it privately until the first administrator is created.
3. `runtime_database_secret_arn`: JSON with username `enterprise_ai_app` and a fresh strong password. This password is used by the web process after the migration task creates the role.

Create them in the AWS Secrets Manager console or from protected local files using `aws secretsmanager put-secret-value --secret-id <arn> --secret-string file://<protected-file>`. Set restrictive local file permissions (`umask 077`), do not use shell literals for secret values, and do not print the files. The runtime database JSON is parsed by ECS into `DATABASE_USERNAME` and `DATABASE_PASSWORD`.

RDS manages a separate master/migration password. The migration task execution role alone can retrieve that secret. The web task uses the restricted runtime role. The ECS execution role retrieves task-definition secrets; the application AWS SDK obtains S3/Bedrock access through the ECS task role, not access keys. [ECS task IAM roles](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-iam-roles.html)

## 6. Build the image and push it to ECR

The AWS task architecture is Linux/x86_64. The image build uses the pinned production dependency lock. Include the embedding model in the image so request processing can remain offline at runtime. Model acquisition is an explicit build opt-in and may require outbound access to Hugging Face; this repository did not download or upload a model during this task.

```sh
export RELEASE_TAG="demo-$(date -u +%Y%m%d%H%M%S)"
export ECR_REPOSITORY="$(terraform -chdir=infra/terraform output -raw ecr_repository_url)"
docker buildx build --platform linux/amd64 --load \
  --build-arg INCLUDE_EMBEDDING_MODEL=1 \
  -f backend/Dockerfile.production -t "${ECR_REPOSITORY}:${RELEASE_TAG}" .
docker image inspect "${ECR_REPOSITORY}:${RELEASE_TAG}" --format '{{.Os}}/{{.Architecture}}'
aws ecr get-login-password --region "$AWS_REGION" \
  | docker login --username AWS --password-stdin "${ECR_REPOSITORY%%/*}"
docker push "${ECR_REPOSITORY}:${RELEASE_TAG}"
```

Building downloads dependencies, the official RDS CA bundle, and, when enabled, public model files. Logging into ECR and `docker push` transmits the image to AWS. These commands are provided for the operator and were not executed here. Use an immutable tag and verify the ECR scan result before deployment.

## 7. Run migrations once, then start the API

First, change only the local Terraform variables to set `container_image` to the pushed immutable image URI and keep `desired_count = 0`; plan/review/apply the task-definition change. Wait for RDS to become available. Run the one-off migration task from the ECS console using the `migration_task_definition_arn`, two `public_subnet_ids`, and `application_security_group_id` outputs, with `assignPublicIp=ENABLED`. Verify its stopped-task exit code is zero and protected logs report migration completion. Do not run migrations from each web task.

The migration task applies the repository's current Alembic head, which creates the `vector` extension as part of migration history, then grants the web role table/sequence DML privileges. It does not grant the web role schema-owner or migration privileges. Record the revision from the migration logs and a database query performed through the approved secure operator path.

Only after migration succeeds, change `desired_count = 1`, review another plan, and apply it. The service has a container readiness check against `/health/ready`, an ALB readiness target, and an ECS deployment circuit breaker. `terraform apply` is a billable operator action.

## 8. Bootstrap the first platform administrator

Open `https://<your-domain>/dashboard/platform.html`. The first platform administrator form is enabled only while no platform administrator exists and `PLATFORM_BOOTSTRAP_TOKEN` is configured. Enter the token privately, use the intended administrator email, and choose a unique strong password. This is a credential entry: do not send the token or password to support or put them in logs. After the API confirms creation, sign in at the platform admin page and create the first tenant and its administrator/invitations using the UI.

Do not create default known-password accounts. The bootstrap endpoint becomes unavailable when the first administrator exists. Remove/rotate the bootstrap token secret through the operator's secret procedure after onboarding; task definitions must be updated/redeployed for a changed secret to reach running tasks.

## 9. Choose the AI provider

### Local Ollama (local development only)

Install Ollama from its official distribution, then explicitly download the local model:

```sh
ollama pull qwen2.5:3b
ollama list
curl --fail http://127.0.0.1:11434/api/tags
```

For Docker Desktop on macOS, configure `OLLAMA_BASE_URL=http://host.docker.internal:11434` and `OLLAMA_MODEL=qwen2.5:3b`. The backend checks `/api/tags`, uses a request timeout, asks for a JSON schema, validates the structured output and evidence citations, and fails closed if unavailable. The model only gives purchase analysis; it cannot authorize a decision. These Ollama commands are not relevant to ECS and were not run here.

### AWS-hosted Bedrock

Do not point ECS at Ollama on a laptop. Set `llm_provider = "bedrock"`, `bedrock_model_id`, and the exact `bedrock_invoke_model_arns` for an enabled model or inference profile in the selected region. Confirm model access, region routing, token limits, pricing, data-use terms and quotas in your AWS account. The code uses the Bedrock Runtime `Converse` API through Boto3 and the task role; status checks use the Bedrock control plane and do not invoke a model. The task policy grants `bedrock:InvokeModel`, `bedrock:GetFoundationModel`, and `bedrock:GetInferenceProfile`, scoped to the exact model/profile ARNs supplied in Terraform. For inference profiles, include the ARNs required by AWS for the selected profile and its underlying model targets. Inference calls are usage-billed. [Bedrock Converse API](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html), [model IDs](https://docs.aws.amazon.com/bedrock/latest/userguide/foundation-models-reference.html), [regional inference profiles](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-support.html), [Bedrock pricing](https://aws.amazon.com/bedrock/pricing/).

## 10. Verify service and recover safely

```sh
curl --fail --show-error "https://<your-domain>/health"
curl --fail --show-error "https://<your-domain>/health/ready"
aws ecs describe-services --cluster "$(terraform -chdir=infra/terraform output -raw ecs_cluster_name)" \
  --services "$(terraform -chdir=infra/terraform output -raw ecs_service_name)"
```

Use CloudWatch logs and SNS-confirmed CPU alarm emails. Verify the Bedrock/Ollama status, create two synthetic tenants, and rerun the documented API/browser acceptance suite before any pilot. Confirm RDS automated backups and perform an isolated restore drill. Keep real external execution disabled: purchase orders remain mock-only.

For application rollback, deploy the previous immutable image only after checking forward/backward schema compatibility. A container rollback does not undo Alembic changes. For a database incident, stop writes and use the approved RDS snapshot/PITR restore or a forward migration. Do not destroy resources as a cleanup shortcut. The database and S3 bucket have deletion protections; deleting them requires a separately reviewed plan and verified recovery point.

## Owner-run sequence and cost checkpoints

This is the complete manual sequence. It was not executed in this repository session.

1. **Choose AWS account and region.** Use a dedicated non-production account; choose region, existing public Route 53 zone/domain, two valid AZs, supported PostgreSQL 17 minor version, approved Bedrock model/profile if needed, and spending ceiling.
2. **Authenticate using AWS CLI or SSO.** Set `AWS_PROFILE`/`AWS_REGION`, run `aws sso login`, and verify `aws sts get-caller-identity` locally. Never share the output.
3. **Set required Terraform values.** Copy the safe example to ignored `terraform.tfvars`; fill `domain_name`, `route53_zone_id`, `budget_alert_email`, `availability_zones`, `db_engine_version`, and confirm `aws_region`, DB class/storage, CIDRs, tags. Keep `desired_count=0`. Set a real immutable `container_image` only once built. For Bedrock supply `llm_provider`, `bedrock_model_id`, and exact `bedrock_invoke_model_arns`.
4. **Initialize and validate Terraform.** Run `terraform -chdir=infra/terraform init`, `terraform -chdir=infra/terraform fmt -check -recursive`, and `terraform -chdir=infra/terraform validate`. Preserve and review `.terraform.lock.hcl`. These commands do not provision resources.
5. **Create and inspect a plan.** Run `terraform -chdir=infra/terraform plan -var-file=terraform.tfvars -out=demo.tfplan`, then `terraform -chdir=infra/terraform show demo.tfplan`. Plan can read AWS account state; keep it private and review account, region, IAM, network exposure, DNS, RDS, budget and cost.
6. **Provision the reviewed plan.** Owner approval is required. `terraform apply` creates billable VPC, RDS, ECS/ECR, S3, ALB, Secrets Manager, CloudWatch/SNS, ACM, Route 53 and Budget resources. A zero ECS desired count does not stop RDS, ALB, IP, storage and other charges.
7. **Set secrets securely.** Add a random 64-hex JWT key, one-time bootstrap token, and runtime DB role JSON to the Terraform-created Secrets Manager secret containers. RDS separately manages its migration/master secret. Do not put values in source, tfvars or terminal literals.
8. **Build the production image with embeddings.** Run `scripts/aws/build-production-image.sh --tag <immutable-tag> --include-embedding-model`. This downloads the official RDS CA trust bundle and configured embedding model during the build. Review image contents and scan results.
9. **Upload to ECR.** Set `AWS_PROFILE`, `AWS_REGION`, `ECR_REPOSITORY`, and `IMAGE_TAG`, then run `scripts/aws/push-image-to-ecr.sh` and confirm its prompt. Upload, ECR storage and transfer may incur charges. No upload occurred here.
10. **Run database migrations once.** Point `container_image` at the uploaded immutable URI, keep desired count zero, review/apply that task definition, and run the one-off migration task. Verify its exit code, protected logs, Alembic head and restricted runtime role before API startup.
11. **Start the application.** Set `desired_count=1`, review/apply, then verify ECS health and `/health` plus `/health/ready`. Fargate, RDS, ALB, logs and networking remain billable while running.
12. **Bootstrap the first platform administrator.** Open `/dashboard/platform.html` over HTTPS and enter the private one-time token. Remove/rotate the token and redeploy after successful creation.
13. **Onboard synthetic tenants and users.** Use the UI to create an organization, its administrator, employees, evaluator and approver. Avoid manual SQL seeding.
14. **Verify Bedrock configuration.** Confirm account model access, region, profile/model identifier and IAM status. Status checks do not invoke a model; a live inference is usage-billed and must be separately accepted/budgeted.
15. **Verify S3 permissions.** Use synthetic documents and artifacts to test tenant-prefix upload/read/metadata/delete and version recovery. S3 requests/storage/transfer may incur charges.
16. **Run six-workflow cloud acceptance.** Verify tenant isolation, policy/approval, audit, stale evidence and idempotency for all six workflows; confirm external actions remain mock-only.
17. **Check monitoring and actual costs.** Confirm alarm subscription, CloudWatch logs/metrics, tags and budget alerts. An AWS Budget is notification only, not a cap; recalculate with account/region usage in AWS Pricing Calculator.
18. **Use the documented rollback and cleanup procedure.** Prefer a previously verified compatible image and a forward migration or approved restore; do not assume migration downgrade is safe. Scale ECS to zero or stop RDS only under the approved data/availability policy. Do not destroy RDS/S3 without a reviewed removal plan and verified recovery point.

## Current release gates

No AWS account, domain, quotas, Bedrock access, account-specific cost calculation, runtime restore, AWS deployment, or production behavior has been verified. Disposable PostgreSQL regression and actual local retrieval evidence are in [`../testing/ACCEPTANCE_TEST_REPORT.md`](../testing/ACCEPTANCE_TEST_REPORT.md); updated dashboard dialogs still require signed-in browser acceptance. Application-level tenant filtering is present, but PostgreSQL RLS is not. Terraform and production Compose configure PostgreSQL `verify-full` with the CA bundle baked into the production image; no AWS/RDS handshake has been tested. The task policy scopes the Bedrock invoke and read-only status actions to the configured model/profile ARNs.
