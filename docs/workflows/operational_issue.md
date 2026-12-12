# Operational issue workflow

## Implemented scope

Intake validates an affected service and a severity of `low`, `medium`, `high`, or `critical`. Processing classifies by the normalized service identifier and evaluates tenant-configured severity rules. It does not call an LLM, monitoring provider, incident-management service or remediation tool.

## Tenant policy

Policy type: `operational_issue`. Example:

```json
{
  "required_reviewer_roles": ["approver"],
  "escalate_severities": ["high", "critical"],
  "reject_severities": []
}
```

A configured rejected severity produces a terminal rejection. A configured escalation severity produces the explicit decision outcome `escalate`, a priority human-review requirement, and an escalated marker in the dashboard. Other severities still require independent review. Escalation is a workflow/audit status; it does not notify an on-call service.

## Lifecycle and APIs

1. `POST /api/v1/requests` validates and stores the issue under the authenticated tenant.
2. An `admin` or `decision_evaluator` calls `POST /api/v1/domain-workflows/operational_issue/{request_id}/process`.
3. The active tenant policy determines `require_human_review`, `escalate`, or `reject`; the service records a `Decision`, request event and audit record.
4. A different user with the policy-required role reviews with `POST .../{request_id}/review` using approve/reject and a required comment.
5. An independent admin/approver calls `POST .../{request_id}/execute-mock` after approval. It records a mock incident disposition only and is idempotent.

Administrators manage and activate immutable versions through `/api/v1/policies/domain/operational_issue` and `/api/v1/policies/domain/operational_issue/{policy_id}/activate`.

## Limits

No SLA clock, assignment queue, incident correlation, alert notification, service-health query, remediation or real incident adapter exists. CSV import does not currently construct structured issue `category_details`; imported rows fail safely at processing and should be submitted through the structured request API/UI. “Escalated” is recorded for audit and shown in the dashboard but does not page a human. No real operational-system action is taken.
