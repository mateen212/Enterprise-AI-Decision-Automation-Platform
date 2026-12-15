# AWS demonstration cost estimate

**Planning estimate originally prepared:** 2026-12-13; pricing spot-check updated 2026-12-15. **Example region:** `us-east-1` (not selected by the user). **Budget:** USD 100/month is an alert threshold, not a spending cap.

## Assumptions

One Linux/x86 Fargate task at 0.5 vCPU/2 GiB for 730 hours, one single-AZ `db.t4g.small` RDS PostgreSQL instance with 20 GiB gp3 storage and seven-day backups, one public ALB with light traffic, four Secrets Manager secrets (three application secrets plus the RDS-managed master-user secret), three public IPv4 addresses for two ALB nodes and one Fargate task (actual allocation can vary), small S3/ECR/log volumes, existing Route 53 hosted zone, and no NAT Gateway. No Bedrock tokens, taxes, WAF, multi-AZ, premium support, unusual snapshots, or significant transfer are included.

The current Terraform topology is cost constrained: it places the ECS task in public subnets with a public IP to avoid NAT Gateway hourly/data processing fees. Its security group accepts inbound app traffic only from the ALB. RDS is private. This is not the preferred high-security production network pattern. The ALB and RDS continue charging even while ECS desired count is zero.

The production image includes the Amazon RDS CA bundle fetched during image build from AWS's official trust store. This adds no separate monthly AWS service charge; build-network usage and image storage are included in the rough ECR/build assumptions. The estimate does not include a separate NAT Gateway or private endpoint architecture.

## Rough monthly ranges

| Component | Approximate USD/month | Notes |
|---|---:|---|
| Fargate, one 0.5 vCPU/2 GiB task | $20–$25 | Based on AWS's Linux/x86 N. Virginia per-second example rates; billed for requested CPU and memory. |
| Single-AZ RDS + 20 GiB storage + backup overhead | $25–$40 | Exact class/region/storage/backup prices and T-family CPU credits vary. |
| Application Load Balancer + low LCU use | $20–$30 | ALB hourly runtime plus LCU usage; public IPv4 charges are listed separately. |
| Public IPv4 for ALB/tasks | about $11+ | Three addresses × $0.005/hour × 730 hours; actual address count may differ. |
| Secrets Manager (4 secrets) | about $1.60 + API requests | Three application secret containers plus the RDS-managed master secret; AWS lists $0.40/secret/month plus API-call pricing. |
| S3, ECR, CloudWatch logs/metrics, SNS, DNS queries | $3–$15 | Workload and retention dependent; an existing hosted zone is assumed. |
| Bedrock inference | excluded | Per-model, region, input/output token and profile dependent. |
| **Planning total** | **roughly $80–$120/month** | Can exceed $100 before LLM usage, particularly with higher ALB traffic, database CPU credits, log volume, data transfer or snapshots. |

The estimate is a screening range, not a quote or guarantee. Fargate price depends on OS, architecture, CPU, memory and duration; RDS depends on instance-hours, storage, I/O, backups and transfer; an ALB has hourly and per-LCU charges; and public IPv4 has an hourly charge. AWS currently documents those billing dimensions and publishes the official rate tables/calculator. [Fargate pricing](https://aws.amazon.com/fargate/pricing/), [RDS PostgreSQL pricing](https://aws.amazon.com/rds/postgresql/pricing/), [ALB pricing](https://aws.amazon.com/elasticloadbalancing/pricing/), [VPC public IPv4 pricing](https://aws.amazon.com/vpc/pricing/), [Secrets Manager pricing](https://aws.amazon.com/secretsmanager/pricing/), [S3 pricing](https://aws.amazon.com/s3/pricing/), [CloudWatch pricing](https://aws.amazon.com/cloudwatch/pricing/), [AWS Pricing Calculator](https://calculator.aws/).

Pricing review on 2026-12-15 reconfirmed AWS's published public IPv4 charge at USD 0.005 per address-hour and confirmed the ALB has separate runtime and LCU charges. Those dimensions support the estimate's roughly USD 11/month for three continuously allocated addresses, although the number of ALB node addresses can vary. Terraform enables an RDS-managed master-user secret in addition to its three application secret containers, so this estimate counts four Secrets Manager secrets. AWS states RDS-managed master passwords are stored in Secrets Manager; API calls are charged separately. Recalculate with the selected region/AZs, task runtime, ALB traffic, DB class/version, storage/I/O/backups, logs, S3 usage, ECR retention, and Bedrock tokens before provisioning. Bedrock and any NAT Gateway/private endpoint costs are excluded from the stated range. Current price references: [RDS-managed master secret](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/rds-secrets-manager.html), [VPC public IPv4](https://aws.amazon.com/vpc/pricing/), [ALB](https://aws.amazon.com/elasticloadbalancing/pricing/), [Fargate](https://aws.amazon.com/fargate/pricing/), [Secrets Manager](https://aws.amazon.com/secrets-manager/pricing/).

## Does it fit USD 100?

**Not reliably as configured.** At low demonstration traffic it may land near USD 100/month, but it can exceed the target. The configured AWS Budget emails at 80% actual and 100% forecast; AWS Budgets does not stop or cap resources. Bedrock inference is extra. Confirm a same-day calculator estimate for the user's account and selected region before provisioning.

The least costly lever is stopping the ECS service and RDS instance when not in use, while remembering that RDS storage/backups and the ALB/public addresses can still charge. Stopping RDS causes downtime and must follow the database stop/backup policy. Deleting resources is not a routine cost-control step because the Terraform protects the database and bucket. A production private-subnet design generally adds NAT or interface endpoint costs; do not trade away a security boundary without a deliberate architecture review.
