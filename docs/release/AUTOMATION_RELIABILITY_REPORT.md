# Automation Reliability Report

**Review date:** 2026-12-11

## Implemented boundary

Module 9 executes a mock purchase-order action only. The executor reloads an active tenant and user, requires the current admin role, revalidates decision authority and request payload binding, persists a stable action key and authorization snapshot, and enforces both idempotency-key and request/action uniqueness. See [mock executor](../../backend/app/automation/mock_purchase_order.py#L231).

Success/failure, audit events, request events, duplicate requests, changed payloads, and reconciliation behavior are exercised by the automation tests in `backend/app/tests/test_mock_purchase_order_automation.py`. No real ERP/finance provider is connected.

## Reliability limitation

The mock adapter is called after a database flush and before the action transaction commits. That ordering is adequate for the deterministic local mock, but a real provider could accept an action and then time out before the application commits. Current reconciliation retries the mock `create` operation for a failed action; it cannot query a provider by correlation ID or determine whether a real external action already succeeded. The schema and service do not yet provide provider-side status lookup or a durable `unknown` state for that uncertain outcome.

Therefore mock tests do **not** establish real external-action reliability. No live integration or provider outage was simulated.

## Provider-neutral contract required before integration

1. Persist an immutable action intent and stable idempotency key before sending.
2. Record provider name, request/correlation ID, and idempotency key separately from the business payload.
3. Model `pending`, `submitted`, `completed`, `failed`, and `unknown` explicitly.
4. Require provider idempotency or status lookup before retrying an uncertain submission.
5. Revalidate tenant, active actor role, authoritative decision, policy version, approval, and request payload immediately before dispatch and reconciliation.
6. Append each attempt and reconciliation result to an immutable history; do not overwrite completed provider evidence.
7. Test timeout before acceptance, timeout after acceptance, duplicate response, unavailable provider, and lookup failure using a deterministic provider simulator.

This interface remains design work; the application is mock-only. Release verdict is not based on a claim of external automation integration.
