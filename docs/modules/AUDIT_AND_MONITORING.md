# Module 10: Audit and Monitoring

## Responsibility

Module 10 records and exposes tenant-scoped governance events, request timelines, HTTP health, correlation IDs, and bounded operational metrics. It provides evidence for review; it does not make business decisions or replace security logs and infrastructure monitoring.

## Implementation

- `AuditLog` is append-only at the application layer and protected against direct PostgreSQL updates/deletes by a trigger. Foreign-key cascades remain possible for tenant cleanup.
- Audit entries carry tenant, actor, entity, request/workflow/decision/approval/action links, event type, outcome, source, schema version, timestamp, and redacted metadata.
- `GET /api/v1/audit` supports tenant-scoped filters and pagination. `GET /api/v1/audit/events/{event_id}` and `GET /api/v1/audit/requests/{request_id}/timeline` provide event and joined lifecycle views. Only `admin` and `auditor` roles can use these routes.
- Middleware accepts a bounded ASCII `X-Correlation-ID` or generates a UUID, returns it to the client, and adds it to structured request logs. Logs omit request bodies, credentials, and tenant/request identifiers as metric labels.
- `/health` is liveness; `/health/ready` checks database readiness. `/internal/metrics` exposes in-process HTTP request counts and cumulative duration by method and status class to administrators and auditors.

## Limitations and operations

Metrics are process-local and reset on restart; they are not a Prometheus exporter or durable time series. The current counters cover HTTP traffic only, not per-workflow/provider/model SLIs. Audit records share the application database and are not tamper-proof against a database owner or host administrator. Configure independent database backups, restricted DB access, log retention, alerting, and off-host audit export before production use. Health checks do not prove that Ollama, vector search, model artifacts, or external integrations are available.

## Verification

`backend/app/tests/test_audit_monitoring_and_model_governance.py` covers redaction, bounded metric labels, tenant filtering, role denial, audit immutability, and timeline joins. Tests must use a disposable PostgreSQL database at the current migration head.

## Example synthetic timeline

A request timeline may show `request_submitted` -> workflow `step_started` / `step_completed` -> `ml_prediction_created` and `llm_analysis_created` -> `decision_approved` or `approval_created` -> `approval_approved` -> `automation_completed`. Event availability depends on which service paths ran; this sequence is an illustrative synthetic shape, not a claim that an external business system executed.
