# Production Operations Runbook — Draft for Deployment Design

**Status:** operations design. Terraform passed local provider-backed validation but has not been planned against an AWS account or applied; production infrastructure and integrations are not configured.

## Before a deployment

- Select and approve account, region, domain, identity provider, data residency, availability target, RPO/RTO, retention, budget, and egress policy.
- Build and scan an immutable production image. Supply secrets through a secret manager and use a least-privilege runtime role.
- Review and manually provision the candidate stack in [`docs/deployment/AWS_DEPLOYMENT_GUIDE.md`](../deployment/AWS_DEPLOYMENT_GUIDE.md). The current cost-constrained example uses public Fargate task subnets (app ingress only from ALB), private single-AZ RDS, private versioned S3, HTTPS ingress, CloudWatch/SNS and budget alerts.
- Back up and restore-test the database and document store. Run schema migrations as an explicit one-off deployment operation, not at every API startup.
- Verify operator bootstrap, tenant onboarding, suspension behavior, and cross-tenant object authorization in a staging environment.

## Release and rollback

1. Record the image digest, migration revision, deployment owner, and change window.
2. Apply the forward migration once using the approved migration identity.
3. Deploy the prior-compatible API image and verify liveness, readiness, auth, and tenant-scoped smoke checks.
4. Roll back the application image if checks fail. Do not assume database downgrade is safe; follow the verified backup/forward-fix incident plan.
5. Preserve deployment logs and audit events; document any recovery point and data-loss interval.

## Current operational gaps

No cloud resources have been provisioned, no AWS runtime has been tested, and no restore rehearsal or approved RPO/RTO exists. The S3 adapter is implemented and fake-client tested only. Production API and migration tasks now require TLS `verify-full` and a readable RDS CA bundle; an actual RDS certificate/hostname handshake remains a deployment gate. PostgreSQL RLS, WAF, broad error/latency alarms, rate limits, external integrations and tested incident response remain gates. The local Compose API port is published on all host interfaces; do not expose this development Compose configuration as production ingress.
