# Modules 7–9 Targeted Remediation Report

**Review status:** remediation implemented and verified against the local test suite and a disposable PostgreSQL database. This is a targeted code review, not a production readiness certification.

## 1. Repository state

- Branch: `main`
- HEAD: `f3e64dc2ba5a456dc658ca5d7ef62c98f7960ff5`
- Worktree: 9 tracked files modified, one new Alembic migration, and the pre-existing untracked `sds.txt`. The latter was not read or modified.
- No files were staged; no commit, branch, or history changes were made.
- `git diff --check` completed successfully. No `.env` files or secrets were read.

## 2. Files and modules inspected

- Decision, policy, approval, and request authority: `backend/app/decisions/service.py`, `backend/app/api/routes/decisions.py`, `backend/app/decisions/payload.py`
- Workflow and purchase automation: `backend/app/automation/mock_purchase_order.py`, `backend/app/api/routes/automation.py`, `backend/app/api/routes/workflows.py`
- Persistence and constraints: `backend/app/models/entities.py`, migration lineage under `backend/migrations/versions/`, including new `9c4b2a1f7e60_module_7_9_bound_authority.py`
- Existing ML freshness and active-deployment decision checks in `backend/app/decisions/service.py`
- Regression coverage: `backend/app/tests/test_purchase_request_workflow.py`, `test_decision_and_approval_authorization.py`, `test_mock_purchase_order_automation.py`, and PostgreSQL fixtures in `test_knowledge_ml_llm_postgres.py`

## 3. Confirmed findings and disposition

### Decision and approval authority — High, remediated

The decision service now enforces active tenant and actor membership, request ownership or the `admin`/`decision_evaluator` role, and tenant-scoped request access at the service boundary. The workflow entry point derives its actor from the persisted workflow run rather than caller-supplied identity. The public decision route has no internal-identity override. See [service authorization](../../backend/app/decisions/service.py#L1244) and [workflow identity derivation](../../backend/app/decisions/service.py#L1292).

Approval resolution serializes on the tenant row and validates current request state, submitter separation, decision authority, policy, and the bound payload before resolving. See [approval resolution](../../backend/app/decisions/service.py#L1366).

### Request payload integrity — High, remediated

The canonical digest now covers the complete JSON object, including extra/custom fields; object keys are sorted and numeric forms normalized, while null remains distinct from an absent field. Non-finite or non-JSON values fail validation. This prevents changing a field omitted by an allowlist from preserving an old decision or approval. See [canonical payload hashing](../../backend/app/decisions/payload.py#L8).

### Policy activation, supersession, and concurrency — High, remediated

Policy activation/deactivation and decision creation use the tenant row as the lifecycle serialization lock. Decision creation revalidates policy before commit. Policy supersession or revocation marks existing authoritative decisions non-authoritative, returns affected final requests to `in_review`, and records request events. Approval and automation authorization also take the tenant lock before validating authority. See [authority invalidation](../../backend/app/decisions/service.py#L356) and [request state reset](../../backend/app/decisions/service.py#L87).

### ML evidence freshness and active model validation — No remaining confirmed defect in reviewed paths

The decision path rejects missing/stale prediction timestamps and inactive deployments before auto-approval. Tests cover missing timestamps, inactive deployments, and invalid confidence. No ML-path change was needed in this remediation. This finding is limited to the reviewed decision-evaluation path and is not a review of every model-serving integration.

### Automation authorization and idempotency — High, remediated

Execution checks tenant and request status, current authoritative decision, workflow binding, current payload hash, policy, approval status/role/freshness, and caller authorization. Existing idempotency records with absent or malformed hashes now fail closed; they are not silently repaired. Database uniqueness and concurrent execution coverage protect duplicate creation. See [automation decision validation](../../backend/app/automation/mock_purchase_order.py#L92) and [idempotency checks](../../backend/app/automation/mock_purchase_order.py#L263).

### Migration lineage and database constraints — High, remediated

The forward migration follows `7a8b9c0d1e22` and is now head `9c4b2a1f7e60`. It audits unbound legacy records, revokes authoritative decisions, cancels affected active/approved approval tasks and non-cancelled automation actions, returns affected final requests to review, preserves legacy action result data, then adds state-aware SHA-256 constraints. It does not fabricate hashes or restore authority. See [migration](../../backend/migrations/versions/9c4b2a1f7e60_module_7_9_bound_authority.py#L20).

Downgrade removes the stricter constraints but intentionally leaves invalidated records invalidated and their hashes cleared. Reapplying old authority requires explicit operational review; downgrade is not an authorization rollback.

## 4. Risk ranking

| Severity | Status | Finding |
| --- | --- | --- |
| Critical | None confirmed | No confirmed critical defect remains in the inspected paths after remediation. |
| High | Remediated | Decision/approval authorization boundaries; payload binding; policy lifecycle races; automation authorization/idempotency; persistence constraints and legacy rows. |
| Medium | Residual limitation | The new workflow-derived decision entry point is an internal service function; the current workflow route does not itself invoke decision evaluation. Evaluation remains available through the existing decision route and a trusted workflow service call. |
| Low | Residual limitation | Hash validity is enforced as a 64-character lowercase SHA-256 hex string in Postgres, but the database cannot verify that a stored digest matches the JSON payload. Application authorization paths recompute and compare it. |

No other confirmed defect is reported. Severity describes the pre-remediation risk; the table records current disposition.

## 5. Tests available and observed results

Available tests include SQLite service/API tests, PostgreSQL tenant-isolation and concurrency tests, workflow and automation idempotency tests, hash tampering tests, and ML evidence freshness/active deployment tests.

Observed verification:

- Full suite on the disposable PostgreSQL database: **152 passed, 4 warnings** (42.63 seconds). The pytest process printed the complete summary; the command session ended before its exit code could be separately polled.
- `alembic upgrade head` on a clean disposable PostgreSQL database succeeded.
- Migration lineage check: `alembic check` reported **No new upgrade operations detected**.
- Migration legacy-data exercise: downgraded only the disposable database to `7a8b9c0d1e22`, seeded unbound decision/approval/action rows, upgraded to head, and observed decision `revoked`, approval and action `cancelled`, request `in_review`, hashes cleared, and audit/request events retained.
- `git diff --check` succeeded.
- Local-host Python test attempts could not run because `python` was unavailable and `python3` lacked pytest. Tests were therefore run in the existing API container against the dedicated, no-volume disposable PostgreSQL container. No persistent development database or production system was migrated or accessed.

## 6. Adversarial coverage added

- Ordinary unauthorized user, cross-tenant actor, inactive actor/tenant, owner/evaluator authorization, workflow actor derivation, and forged public internal-identity query.
- Policy supersession/deactivation races against decision creation; concurrent activations; approval resolution racing supersession.
- Payload mutation across custom and business fields, nested values, null/absent values, number normalization, and non-finite numbers.
- Missing/malformed decision, approval, and automation hashes, including database constraint rejection on PostgreSQL.
- Automation idempotency, request/payload changes before execution or reconciliation, and concurrent duplicate action attempts.

## 7. Remaining adversarial tests

- End-to-end workflow orchestration that creates a persisted workflow run and invokes `evaluate_workflow_decision`, then carries the resulting authority through approval and automation. Current coverage tests the internal entry point and the public decision API separately.
- A stress test with multiple independent application workers repeatedly activating/deactivating policies while approvals and automation execute. Current PostgreSQL race tests cover the principal serialized interleavings but are bounded deterministic cases.
- Upgrade rehearsal against a sanitized, production-shaped database snapshot to measure lock duration and review the exact legacy record counts before deployment. No production database was accessed as part of this work.

## 8. Minimal remediation delivered

1. Enforce decision authority inside the service and derive trusted workflow identity from persisted workflow state.
2. Hash the complete canonical request payload and compare it at decision, approval, and automation boundaries.
3. Serialize policy lifecycle and authorization transitions; revoke/supersede stale authority and reset affected requests to review.
4. Fail closed for unbound existing automation records and enforce hash requirements with model and PostgreSQL constraints.
5. Add a forward-only-safe migration that audits and invalidates unbound legacy authority without manufacturing evidence.
6. Add adversarial unit/API/PostgreSQL tests for the affected boundaries and races.

No changes outside this remediation scope were made. No commit was created. The repository remains on `main` at the original HEAD; the user’s pre-existing `sds.txt` remains untouched.
