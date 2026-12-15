# AWS Production Readiness Gaps

**Review date:** 2026-12-15 (Asia/Karachi)
**Deployment status:** not deployed; no AWS account/API/resource was accessed.

## Local preparation now present

- Formatted but unapplied Terraform exists at `infra/terraform/` for a cost-constrained ECS/Fargate + RDS PostgreSQL + S3 demonstration stack.
- S3 adapters for knowledge documents and ML model artifacts are implemented and fake-client tested.
- A Bedrock Converse provider adapter is implemented and tested with mocks.
- Deployment, migration/role provisioning, first-admin bootstrap, monitoring, cost, and production verification instructions exist in `docs/deployment/` and `docs/operations/`.
- A fresh disposable PostgreSQL + pgvector migration and test run passed. This is local test evidence, not AWS compatibility or deployment evidence.

## Open release gates

- **Terraform:** local init with `-backend=false`, formatting, and provider-backed `validate` passed with AWS provider 6.75.0. No account-specific plan, independent peer review, or apply has occurred. Inspect account/region, resource policies, networking, task-role separation, and cost in a reviewed plan before provisioning.
- **Network:** the demo avoids NAT by placing Fargate tasks in public subnets with public IPv4; ingress to port 8000 is restricted to the ALB and RDS is private. This is a cost trade-off, not a production network recommendation. There is no WAF, dedicated private app egress path, or explicit egress allowlist.
- **Database transport:** production task configuration now uses `sslmode=verify-full` and the RDS global CA bundle baked into the image. URL construction and fail-closed CA configuration are covered by unit tests. A live RDS certificate/hostname handshake remains unverified.
- **Tenant isolation:** PostgreSQL RLS is absent. Application authorization and tenant predicates need an independent review and adversarial two-tenant acceptance; decide whether to add RLS or document an approved compensating-control exception.
- **Object storage:** no live IAM/S3 authorization, version recovery, retention, restore, or malware scanning was tested. Fake-client tests do not prove task-role policies or AWS behavior.
- **AI:** Ollama was unreachable in the latest local status check. Bedrock is not configured or live-invoked; account access, region/model/profile, data terms, quota, structured output, latency and cost remain unchecked.
- **Operations:** no cloud backup/restore rehearsal, RPO/RTO, alarm delivery, incident response exercise, image scan, load/security test, rollback rehearsal, production identity provider, or secret rotation test.
- **Cost:** the `us-east-1` screening estimate is roughly USD 80–120/month under explicit assumptions, before inference and variable charges. The budget is alerts only, not a cap. Obtain an account/region-specific calculator estimate.
- **Application:** browser acceptance after the newest controls is pending sign-in. Real integrations remain mock-only. No production-readiness claim follows from passing tests.

See [`AWS_DEPLOYMENT_REPORT.md`](AWS_DEPLOYMENT_REPORT.md), [`../deployment/AWS_DEPLOYMENT_GUIDE.md`](../deployment/AWS_DEPLOYMENT_GUIDE.md), and [`../deployment/COST_ESTIMATION.md`](../deployment/COST_ESTIMATION.md) for the current preparation evidence and operator steps.
