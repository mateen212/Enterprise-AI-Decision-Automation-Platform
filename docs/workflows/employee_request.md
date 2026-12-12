# Employee request workflow

## Implemented scope

The shared request endpoint validates employee leave and system-access submissions and derives the tenant and owner from the authenticated identity. Processing is a separate evaluator action. This service uses deterministic data checks only; it does not call an LLM, HR system, identity provider or leave-balance service.

## Tenant policy

Policy type: `employee_request`. Administrators create immutable versions and activate one tenant version. Example:

```json
{
  "required_reviewer_roles": ["approver"],
  "maximum_leave_days": 20,
  "restricted_resources": ["production-root"]
}
```

A leave request longer than `maximum_leave_days` is rejected. A system-access request for a case-insensitive resource in `restricted_resources` is rejected. Other requests require independent human review. The policy limits reviewer role names to existing `admin` and `approver` roles; it cannot grant either role to a user.

## Lifecycle

1. `POST /api/v1/requests` validates request type, title, description, request kind and leave dates/access resource.
2. An `admin` or `decision_evaluator` calls `POST /api/v1/domain-workflows/employee_request/{request_id}/process`.
3. The service applies the active tenant policy and records a `Decision`, `RequestEvent` and audit event. Missing or invalid active policy fails closed.
4. A different user with a policy-required role calls `POST .../{request_id}/review` with `approve` or `reject` and a comment. Owners cannot review their own requests.
5. After approval, an independent `admin` or `approver` calls `POST .../{request_id}/execute-mock`. The persisted action is idempotent and records a mock HR result only; no HR system is contacted.

Policy APIs use `/api/v1/policies/domain/employee_request` (GET/PUT) and `POST /api/v1/policies/domain/employee_request/{policy_id}/activate`.

## Statuses and limits

Requests move through `submitted`, `in_review`, `approved`/`rejected`, and `completed` for permitted mock completion. Events preserve evaluation, review and action history. The leave duration check is a calendar-day count inclusive of start and end dates; it does not know balances, holidays, country rules or protected leave requirements. No cancellation, manager routing, leave ledger, request-information flow or production HR integration exists. CSV import does not currently construct structured employee `category_details`; such imported rows fail safely during processing and should be submitted through the structured request API/UI. The dashboard exposes tenant policy editing, evaluator processing, independent review, mock action, and event detail.
