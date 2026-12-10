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

## Idempotency and reconciliation

The tenant-scoped automation table has both an idempotency-key unique constraint
and a tenant/request/action-type unique constraint. Replay returns the existing
action. A failed mock action remains persisted as `failed` and reconciliation
changes it to `completed` only after authority is revalidated. No live external
purchase order or payment is created.
