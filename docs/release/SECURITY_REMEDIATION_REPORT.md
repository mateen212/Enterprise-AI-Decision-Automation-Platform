# Security Remediation Report

**Review date:** 2026-12-11  
**Scope:** authorization and tenant-aware API boundaries in the existing platform.

## Changes

- Decision evaluation now requires an active same-tenant `admin` or `decision_evaluator`; the request submitter is explicitly denied even if they hold one of those roles. Workflow evaluation also requires a persisted run in `ready_for_decision`, uses its persisted creator as the actor, and blocks the creator when they own the request. See [decision service](../../backend/app/decisions/service.py#L1311).
- Decision reads are limited to tenant administrators/evaluators, the request owner, or an assigned approver. Approval lists are scoped to assigned work and the request owner's own tasks; owner-only responses omit comments and decision details. Policy reads require admin/evaluator. See [decision routes](../../backend/app/api/routes/decisions.py#L185) and [service read filters](../../backend/app/decisions/service.py#L1412).
- A shared request authorization helper now limits request/attachment, workflow, analysis, and prediction reads to the owner or allowed tenant roles. Automation, integration, and import history reads are admin-only. These are application-layer checks; they are not PostgreSQL RLS.
- Added regression cases for owner/evaluator separation, decision and approval access, assigned/unassigned approvers, tenant boundaries, administrative access, and request/workflow reads.

## Verification

- Final full suite in the pinned Python 3.13 environment: `python -m pytest -q -p no:cacheprovider backend/app/tests`, connected only to disposable PostgreSQL 17: **187 passed, 0 failed, 0 skipped, 1 warning**. `pip check` and application settings validation also passed in that environment.
- A second full run in the existing Python 3.15 disposable test container produced **187 passed, 0 failed, 0 skipped, 4 warnings**.
- Focused Module 8 suite against disposable PostgreSQL: **46 passed, 3 warnings**.
- The full suite includes API and PostgreSQL-backed tests. It does not prove every API's adversarial isolation or production identity-provider behavior.

## Residual risks

- **High:** PostgreSQL RLS remains absent. An omitted application predicate, compromised application process, or database operator can bypass application object checks. [ADR-009](../decisions/ADR-009-postgresql-row-level-security.md) records the decision, remaining threats, plan, and acceptance tests.
- **Medium:** object-level role rules are implemented in route/service code and are not uniformly enforced by the database. Add direct SQL/RLS tests before a production pilot.
- **Medium:** the complete cross-tenant adversarial matrix across files, vector retrieval, audit, model artifacts, metrics, and the dashboard has not been demonstrated as one runtime acceptance scenario.
- **Low:** security and deprecation warnings remain in test output (see the final report); they did not fail the suite.

No live ERP, finance, customer, or production system was contacted. `.env` and `sds.txt` were not opened.
