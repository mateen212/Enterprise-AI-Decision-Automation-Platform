# Module 8 - Deterministic Decision and Human Approval

## Scope

Module 8 is the deterministic authorization authority for purchase requests.
It evaluates tenant policy, ML and LLM evidence, persists decisions and approval
tasks, and transitions the business request to approved or rejected only through
its own engine.

ML, LLM, and workflow state remain advisory inputs. They cannot approve or
execute a request by themselves.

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
`admin` or `approver`, and a request submitter cannot approve their own request.
The generic request status PATCH endpoint cannot set approved, rejected, or
completed; these states require the decision/approval engine.

## Concurrency

Each workflow run can have one tenant-scoped decision and one tenant-scoped
approval task. Database unique constraints prevent concurrent duplicate decision
or approval creation. Approval resolution locks the task and rejects repeated
resolution.
