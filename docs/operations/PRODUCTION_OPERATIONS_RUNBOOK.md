# Production Operations Runbook — Draft for Deployment Design

**Status:** not deployable as written; production infrastructure and integrations are not configured.

## Before a deployment

- Select and approve account, region, domain, identity provider, data residency, availability target, RPO/RTO, retention, budget, and egress policy.
- Build and scan an immutable production image. Supply secrets through a secret manager and use a least-privilege runtime role.
- Provision private PostgreSQL/pgvector, encrypted durable document storage, TLS ingress, logging, monitoring, alerting, backup retention, and restore procedures through reviewed IaC.
- Back up and restore-test the database and document store. Run schema migrations as an explicit one-off deployment operation, not at every API startup.
- Verify operator bootstrap, tenant onboarding, suspension behavior, and cross-tenant object authorization in a staging environment.

## Release and rollback

1. Record the image digest, migration revision, deployment owner, and change window.
2. Apply the forward migration once using the approved migration identity.
3. Deploy the prior-compatible API image and verify liveness, readiness, auth, and tenant-scoped smoke checks.
4. Roll back the application image if checks fail. Do not assume database downgrade is safe; follow the verified backup/forward-fix incident plan.
5. Preserve deployment logs and audit events; document any recovery point and data-loss interval.

## Current operational gaps

No cloud resources, IaC, production identity provider, S3 adapter, external purchase-order provider, durable centralized metrics, alert configuration, approved RPO/RTO, or cloud restore rehearsal exists. The local Compose API port is published on all host interfaces; do not expose this development Compose configuration as production ingress.
