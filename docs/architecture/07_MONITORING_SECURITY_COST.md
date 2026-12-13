# 07. Monitoring, Security, and Cost

## Current controls

Tenant-scoped API/service queries, role dependencies, request ownership checks, deterministic decision policy, self-approval protections, automation revalidation, idempotency constraints, request payload hashing, and audit metadata redaction form the main application controls. HTTP middleware adds a correlation ID, structured logs, and bounded in-process request metrics. Liveness and DB readiness endpoints are separate.

## Current gaps

Metrics reset on process restart and do not cover business/provider SLIs. Audit data resides in the application database and can be changed by privileged database operators despite application and trigger protections. No centralized alerting, SIEM export, rate limiting policy, WAF, backup restore evidence, or production IAM/network definitions are included. Human and model role assignment lifecycle remains an operator responsibility. LLM/model quality and fairness monitoring are limited.

## Required deployment controls

Use TLS, short-lived credentials, least-privilege IAM/database access, secret rotation, encrypted storage/backups, tested restore, restricted egress, centralized logs and alerting, rate limits, vulnerability management, incident response, and independent audit retention. Avoid sensitive payloads in logs and metric labels. Apply retention/legal requirements before collecting production data.

## Cost model

Cost depends on region, traffic, availability, retention, storage/IO, backups, NAT/data transfer, and model hosting. Main AWS drivers are ECS/Fargate CPU, memory and runtime; RDS compute, storage, I/O and backup; ALB and public IPv4 addresses; data transfer/NAT; CloudWatch ingestion/retention; and any inference service. A dated screening range and assumptions are in [`docs/deployment/COST_ESTIMATION.md`](../deployment/COST_ESTIMATION.md); it is not a quote or spend cap. Recalculate with the [AWS Pricing Calculator](https://calculator.aws/) before provisioning.

## Threat model and operational response

Assets include tenant request/policy data, credentials, model artifacts, verified labels, decisions, approvals, audit history, and action idempotency keys. Trust boundaries include browser-to-API, tenant-to-tenant, API-to-database, API-to-local Ollama, and future cloud service roles. Threat actors include malicious tenant users, compromised accounts, untrusted provider output, malicious prompt content in documents, vulnerable dependencies, and privileged infrastructure operators.

- Cross-tenant ID guessing: derive tenant from authenticated user, apply tenant predicates/composite constraints, return 404 for hidden request detail, and test two-tenant access.
- Self-approval or stale role: check actor/role at resolution and revalidate authority before automation; administrative role lifecycle still needs operational governance.
- Prompt injection/tool misuse: retrieval text and LLM output are untrusted; LLM has no direct action tool or authorization authority; validate schema/citations and apply deterministic policy.
- Artifact replacement: server-generated paths and SHA-256 verification reduce accidental/tampered artifact use; filesystem write access and joblib remain high trust boundaries.
- Audit tampering: application controls and trigger protect ordinary mutation; DB superuser/operator can alter data, so production needs off-host append-only export and restricted access.
- Secret leakage: no secret values in logs/audit; use managed secret store in cloud, rotate credentials, and scan images/source in CI.

## Authentication, encryption, availability, and runbooks

JWT bearer auth and tenant role checks exist. Production must add TLS termination, secure cookie/token policy if browser persistence changes, rate limiting, WAF as appropriate, managed identity federation, secret rotation, encrypted database/storage/backups, dependency/container scans, and incident response. Prompt injection is mitigated by separating language analysis from decision/action authority, but not eliminated; operators review citations and outputs.

No RPO/RTO, SLO, or production sizing commitment exists. Establish API error/latency, workflow handoff, approval age, provider failure, DB saturation, failed/uncertain automation, model label drift, and authorization-denial thresholds. Current metrics are process local; export centrally before relying on alerting. Suggested runbooks: provider outage (hold/retry advisory step), DB outage (stop writes, inspect readiness/pool, restore from backup), stuck workflow (inspect run/events, bounded retry), uncertain automation (manual reconciliation process documented by Module 9), suspicious authorization failures (disable account/role, preserve audit export), failed model review (retain active version), restore and migration rehearsal.

Pricing is region and workload dependent. Monitor compute hours, DB capacity/IO, S3 retention, CloudWatch ingestion, transfer/NAT, backup storage, and LLM tokens. Apply budgets/alerts and per-request provider limits. AWS references and design assumptions are in `06_AWS_DEPLOYMENT_ARCHITECTURE.md`.
