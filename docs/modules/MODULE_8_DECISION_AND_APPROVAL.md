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

## Evaluation authority and staged API

`POST /api/v1/decisions/purchase/{request_id}` evaluates a workflow that has
reached `ready_for_decision`. The service accepts either the request owner or a
user with the tenant `admin` or `decision_evaluator` role. The workflow creator
is not required to hold an evaluator role when they own the request. As
implemented, an owner can therefore invoke a policy-based automatic approval;
the configured `approval_roles` apply to manual approval, not evaluation.
Whether owner-triggered automatic approval is intended business policy remains
an owner decision; this document records current behavior, not an endorsement.

The decision endpoint invokes `evaluate_purchase_decision`. The internal
`evaluate_workflow_decision` helper is not called by Module 7. Evaluation is a
separate request after the workflow API returns `ready_for_decision`; human
approval, when required, is another call to
`POST /api/v1/approvals/{approval_id}/resolve`. Automation is a separate Module
9 call.

Automatic approval requires the sole active, effective, unexpired tenant policy
and valid, tenant/request/workflow-bound ML and LLM evidence. Amount must be at
or below `auto_approve_limit` and not exceed `human_review_above`; high or
unknown ML risk, elevated risk when configured, unclear alignment, or an LLM
review flag routes to human review. A policy conflict is rejected when
`reject_policy_conflicts` is enabled; otherwise conflict alignment routes to
human review. Missing or invalid evidence is held for review. ML prediction
timestamps have a configured maximum age and clock-skew check. LLM analysis is
checked against the request update time and tenant-indexed retrieved citations,
but has no separate fixed maximum age window.

Approvers must be active tenant users with a currently assigned role in the
decision's `approval_roles` snapshot; submitters cannot approve their own
request. Removing an approver's role prevents a pending approval from being
resolved and prevents a previously approved action from executing. Revoking an
evaluator role does not retroactively revoke a decision. Policy expiration is
rechecked when approval is resolved or automation/reconciliation runs; there is
no expiry scheduler in these modules. Activating a replacement policy
supersedes the former policy's decisions and cancels its unresolved approvals.

## Concurrency

Each workflow run can have one tenant-scoped decision and one tenant-scoped
approval task. Database unique constraints prevent concurrent duplicate decision
or approval creation. Approval resolution locks the task and rejects repeated
resolution.
