# Module 9 - Mock Purchase-Order Automation

## Scope

Module 9 implements a mock purchase-order adapter only. It does not call ERP,
CRM, payment, finance, or other live systems.

## Authorization

Execution requires:

1. A tenant-scoped purchase request.
2. An authoritative Module 8 decision.
3. Either an approved decision or a separately approved human approval task.

Rejected, held, pending, cross-tenant, or missing decisions fail closed and do
not create an action.

The API is `POST /api/v1/automation/purchase-orders/{request_id}` and requires
the caller to be an active tenant user with the current tenant `admin` role.
Request ownership alone does not permit execution. A direct automatic decision
may proceed without a human task; a `requires_human_review` or `held` decision
requires a completed approval from an active user who still has a configured
approval role. The endpoint rechecks request, decision, workflow, payload,
policy, prediction evidence, and applicable approval before creating an action.

## Idempotency and reconciliation

The tenant-scoped automation table has both an idempotency-key unique constraint
and a tenant/request/action-type unique constraint. Replay returns the existing
action. A failed mock action remains persisted as `failed` and the separate
`POST /api/v1/automation/purchase-orders/{request_id}/reconcile` operation may
change it to `completed` only after authority is revalidated. The current
implementation does not reconcile actions whose status is `uncertain`; those
are returned unchanged. No live external purchase order or payment is created.

## Authorization binding

Execution revalidates the tenant, request, workflow run, decision, policy,
and applicable approval task. The decision must remain authoritative and the
policy must remain active and within its effective period. Revoked,
superseded, stale, rejected, held, pending, or expired authorization fails
closed.

Idempotency keys are tenant-scoped and durable. Reusing a key with different
action data, request, decision, or payload conflicts. Reconciliation processes
failed actions, cannot re-execute completed actions, and preserves original
failure/reconciliation history.

Execution and reconciliation require an approved request status, an
`approved` or completed decision-ready workflow state, a valid authoritative
policy, and a completed human approval when required. Cancelled, rejected,
submitted and in-review requests cannot execute.

When human approval is required, the original approval actor must still be an
active tenant user and retain at least one configured approval role.

The request remains `approved` after automation; execution records an
`AutomationAction`, a request event, and an audit log. Workflow events, request
events, decision/approval records, and automation audit records are separate
history sources; there is no single Module 7–9 combined history endpoint.

## Payload integrity

Automation stores the canonical request-payload hash in the action and
authorization snapshot. Execution requires the current payload to match the
decision and approval payload hashes. Reconciliation repeats this check and
cannot retry a failed action with modified request data.
