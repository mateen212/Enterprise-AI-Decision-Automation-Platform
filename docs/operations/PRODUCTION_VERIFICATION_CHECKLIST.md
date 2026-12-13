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
- [ ] Change database transport from `sslmode=require` to certificate and hostname verification (`verify-full`) with a maintained RDS CA bundle.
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

As of 2026-12-13, IaC is present locally and formatted but has not been initialized, provider-validated, plan-checked, or applied. No AWS resources, backups, restore drills, Bedrock inference, or deployment were performed. The disposable PostgreSQL regression and cached-model RAG results are recorded in [`../testing/ACCEPTANCE_TEST_REPORT.md`](../testing/ACCEPTANCE_TEST_REPORT.md). The latest dashboard dialog controls still need post-sign-in browser acceptance; SQLite results do not substitute for PostgreSQL evidence.
