# Module 8 - Deterministic Decision and Human Approval

## Scope

Module 8 is the deterministic authorization authority for purchase requests.
It evaluates tenant policy, ML and LLM evidence, persists decisions and approval
tasks, and transitions the business request to approved or rejected only through
its own engine.

ML, LLM, and workflow state remain advisory inputs. They cannot approve or
execute a request by themselves.

## Policy lifecycle

Policy versions are immutable. A repeated identical version is idempotent;
changing an existing version's rules is rejected. New versions are separate
records. Accepted versions use `v<major>` or `v<major>.<minor>`; lexicographic
string ordering is not used for selection.

Creation is inactive by default. Tenant administrators activate or deactivate
versions explicitly. One purchase policy may be active per tenant. Effective
and expiration timestamps are supported. If no sole active, effective,
unexpired policy exists, decisions fail closed.

## Decision evidence and history

Automatic approval requires valid tenant/request/workflow-bound ML and LLM
evidence plus an active policy. Missing or invalid evidence is held for human
review rather than automatically approved.

Decisions retain the policy ID, version, normalized rule snapshot, and evidence
snapshot. Human resolution updates only the approval task and request state;
it does not overwrite the original deterministic decision.

## Approval lifecycle

Tasks support pending, assigned, escalated, approved, rejected, expired, and
cancelled states. Resolution requires server-derived tenant roles to satisfy
the exact configured approval-role snapshot. Due dates are checked when tasks
are accessed or resolved. Assignment, escalation, resolution, request events,
and audit records share the same database transaction.

At resolution and at automation/reconciliation, the associated policy is
revalidated for tenant/type/version, active state, effective date and
expiration. Policy deactivation or expiration revokes the decision
authorization. Deactivating or expiring a policy after human approval prevents
automation until an explicit new authority exists.

Automatic approval requires valid tenant/request/workflow-bound ML and LLM
evidence. Prediction confidence must be finite and within [0,1]. LLM citations
must match indexed tenant chunks from the workflow retrieval set. Missing or
mismatched evidence is held rather than approved.

## Immutable payload authorization

Decision evaluation canonicalizes and hashes the complete decision-relevant
payload (amount, currency, vendor, items, quantities, department, budget,
title, description and category). The hash is persisted with the decision and
approval task. A changed payload prevents approval, execution and reconciliation.

## Policy

Tenant administrators configure purchase policy rules:

- `auto_approve_limit`: maximum amount eligible for automatic approval.
- `human_review_above`: amount threshold requiring human review.
- `require_human_review_for_elevated_risk`: elevated ML risk requires review.
- `reject_policy_conflicts`: policy-conflict analysis produces rejection.
- `approval_due_hours`: approval-task deadline.
- `approval_roles`: role names that may resolve the approval.

These values are tenant-specific. Missing policy, invalid evidence, unknown
predictions, or conflicting tenant configuration fail closed to review or held
status; they do not grant approval.

## Isolation and authorization

Decision and approval lookup is tenant-scoped. Approval resolution requires
server-side tenant membership and the exact configured approval-role snapshot;
a request submitter cannot approve their own request.
The generic request status PATCH endpoint cannot set approved, rejected, or
completed; these states require the decision/approval engine.

## Concurrency

Each workflow run can have one tenant-scoped decision and one tenant-scoped
approval task. Database unique constraints prevent concurrent duplicate decision
or approval creation. Approval resolution locks the task and rejects repeated
resolution.
