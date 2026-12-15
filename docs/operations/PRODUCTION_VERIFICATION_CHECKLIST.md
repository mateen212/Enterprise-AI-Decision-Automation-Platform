# Production verification checklist

This is a release gate, not evidence that production is ready. Mark an item complete only with dated evidence from the target environment.

## Architecture and data

- [ ] Confirm account, region, service quotas and threat model.
- [ ] Confirm RDS PostgreSQL minor version and pgvector availability for the selected region.
- [ ] Confirm public ingress, private database, egress allowlist, VPC endpoints/NAT, and public IP exposure.
- [ ] Establish encrypted/locked remote Terraform state and reviewed role separation.
- [ ] Establish tenant ownership constraints and test tenant isolation across API, RAG, S3, logs, caches, model artifacts and background work.
- [ ] Decide on PostgreSQL RLS or document a reviewed compensating-control exception.

## Identity and secrets

- [ ] Use approved SSO and least-privilege operator access; no long-lived AWS access keys in application runtime.
- [ ] Verify bootstrap token lifecycle, first-administrator creation, invitation/password reset and suspended-user behavior.
- [ ] Verify runtime DB role is distinct from migration/master role.
- [ ] Confirm the production task and migration task both use `sslmode=verify-full`, a current readable Amazon RDS CA bundle, and the RDS DNS endpoint; verify a successful TLS handshake and a hostname-mismatch failure in the target environment.
- [ ] Verify secret rotation and propagation to ECS tasks; confirm no token, password, PII, request body or raw provider error appears in logs.

## Release and data safety

- [ ] Review and scan immutable production image; confirm non-root user, read-only root filesystem, tmp mount and architecture.
- [ ] Run every Alembic revision against disposable PostgreSQL from the chosen supported baseline.
- [ ] Take a pre-migration backup and complete a real isolated restore rehearsal.
- [ ] Verify pgvector extension and actual embeddings/RAG from the target image.
- [ ] Verify S3 upload/download/delete, tenant prefix IAM, version recovery and document authorization.
- [ ] Verify model artifact checksum before activation and inference; test rollback to a prior model.
- [ ] Verify all six workflow browser/API paths, owner self-review rules, stale-policy cases, idempotency, concurrency and audit history.
- [ ] Confirm all integrations remain mock-only unless separately reviewed and approved.
- [ ] Verify Bedrock structured analysis using the selected approved model; prove it cannot authorize any sensitive action.

## Operations and cost

- [ ] Verify alarm delivery, log retention, dashboards, error/latency metrics and alert ownership.
- [ ] Verify backups, retention, RPO/RTO, restore runbook and document/model artifact recovery.
- [ ] Verify deployment circuit breaker, schema compatibility and a tested image rollback.
- [ ] Run load, abuse/rate-limit, file upload and security testing.
- [ ] Calculate regional costs using actual values, including public IPs, ALB, DB, backup, storage, transfer, logs and LLM tokens.
- [ ] Confirm budget alerts; remember they are notifications, not spending caps.
- [ ] Obtain independent security review and explicit business owner acceptance of unresolved risks.

## Current evidence state

As of 2026-12-15, Terraform `init -backend=false`, recursive formatting, and provider-backed `validate` passed locally with AWS provider 6.75.0; no plan or apply was run. `.terraform.lock.hcl` records provider version/checksums and is tracked at current HEAD `db0e91718b83764797269e8aa89e02dfa4d6c2a0`; `.terraform/` is Git-ignored. The fresh full PostgreSQL 17 + pgvector suite passed 294 tests with zero skips and four warnings; details are in [`../testing/ACCEPTANCE_TEST_REPORT.md`](../testing/ACCEPTANCE_TEST_REPORT.md). The browser showed the login form and the user could not sign in, so the updated dialogs remain unverified. No AWS resources, backup/restore drill, Bedrock inference, or deployment were performed. TLS URL construction and fail-closed configuration passed unit tests, but no RDS certificate/hostname handshake has been tested.
