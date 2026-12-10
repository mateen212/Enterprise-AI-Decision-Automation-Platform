# Module 7 - Purchase Workflow Orchestration

## Scope

Module 7 implements a persistent, deterministic purchase-request workflow
state machine. It does not make a business decision, approve or reject a request,
or execute an external action.

## Steps

The purchase workflow executes these steps in order:

1. `request_validation`
2. `tenant_context`
3. `ml_prediction`
4. `knowledge_retrieval`
5. `llm_analysis`
6. `decision_handoff`

The first steps are fail-closed for invalid purchase input. ML/model,
knowledge/retrieval, and LLM/provider failures are recorded on the workflow
task and do not fabricate a decision or approval. Terminal invalid requests
remain failed. Retryable advisory failures are limited to three attempts.

## Persistence and concurrency

`workflow_runs` has a tenant-scoped idempotency key and a tenant-scoped UUID
unique constraint. `agent_tasks` has a unique tenant/run/task constraint.
`workflow_events` records ordered, tenant-scoped state changes.
PostgreSQL uniqueness and row locking prevent duplicate workflow starts.

The migration adds tenant-scoped workflow run columns and prediction/analysis
links. Legacy workflow runs receive stable server-generated idempotency keys.

## Security

Tenant ID is derived from the authenticated user; API callers cannot supply it.
Workflow lookup, event lookup, task lookup, retry, and cancellation are
tenant-scoped. Retry and cancellation require ownership or tenant-admin role.
All evidence lookups and prediction/analysis references remain tenant-scoped.

## APIs

The workflow endpoints are documented in `docs/API_CONTRACTS.md`.
