# Release Readiness Report

**Review date:** 2026-12-11  
**Branch / HEAD:** `main` / `17fa56d2bd09e53b93c2d2328924b41a10ddd1ef` (unchanged)  
**Release verdict:** **READY FOR CONTROLLED DEMONSTRATION**

## Executive summary

This release-hardening pass added object-level authorization for decision/approval data and related request-scoped APIs, enforced independent decision evaluation, added regression coverage, documented the RLS gap, introduced a pinned dependency set and production-oriented container configuration, expanded CI, added a root README, and removed `.DS_Store` from Git tracking while retaining the local file.

The full local test suite passed on disposable PostgreSQL. A populated synthetic database upgraded from `b8d42e1c4f90` through the current migration head with the selected rows preserved. The production image built, Compose configuration validated, and an isolated container served liveness/readiness/dashboard successfully.

This does not establish a complete business lifecycle, production migration compatibility, real provider reliability, AWS deployment, or production readiness.

## Security findings

| Severity | Finding | Change / evidence | Residual risk |
|---|---|---|---|
| High, fixed in application | Tenant members could read tenant-wide decisions/approval records; a request owner could trigger a policy's auto-approval. | Scoped decision/approval reads; admin/evaluator-only policy reads; evaluator role and owner separation-of-duties enforcement; regression tests in `test_decision_and_approval_authorization.py`. | Application-layer only; no RLS. |
| High, mitigated | Request-scoped workflow, analysis, attachment, and ML access lacked consistent object checks. | Added owner/role authorization helper and API checks; full suite passed. | Complete adversarial matrix across every data family remains incomplete. |
| High, open | No database-level tenant boundary. | ADR-009 documents deferral and acceptance plan. | Any omitted predicate, compromised app credential, or privileged operator can cross tenant rows. |
| Medium, open | Audit records lack independent immutable export/retention; DB-privileged operators can alter same-database records. | Application update/delete hooks and migration trigger exist. | No independent WORM/export evidence or recovery exercise. |
| Medium, open | Real external-action timeout/reconciliation is not supported. | Mock-only executor is idempotent and revalidates authority. | No provider-side idempotency/status lookup; do not connect a live provider. |

No unresolved critical defect was observed in the tested application authorization paths. The open High RLS risk prevents a pilot/production claim.

## Test and migration evidence

- Full suite command: `python -m pytest -q -p no:cacheprovider backend/app/tests` in a disposable Python 3.13 container installed from `backend/requirements.lock`, with `DATABASE_URL` and `M3_TEST_DATABASE_URL` pointing to the dedicated `m3_test` PostgreSQL 17 container. Result: **187 passed, 0 failed, 0 skipped, 1 warning**, exit code 0 (Starlette HTTP 422 constant deprecation). `pip check` and settings validation passed. A second full run in a disposable Python 3.15 test image also reported 187 passed, with 4 warnings.
- Focused PostgreSQL decision suite: **46 passed, 3 warnings**.
- JavaScript check: `node --check frontend/app.js` passed.
- Production Compose config: `docker compose -f docker-compose.production.yml config --quiet` passed with synthetic required env values.
- Fresh disposable DB upgrade: reached `f11a10d4f221`.
- Populated synthetic DB: upgraded from `b8d42e1c4f90` to `f11a10d4f221`; two tenant requests, import fingerprints, derived identity keys, attachment metadata, and knowledge metadata remained. No legacy Module 7–9 decisions/actions were present at the starting revision.
- Existing GitHub Actions success is for the unchanged baseline HEAD, not these local changes. CI has not run on this uncommitted diff.

## Deployment and runtime evidence

- Production image build: completed successfully for Linux amd64; dependency `pip check` passed.
- Compose configuration: verified; production Compose stack not started.
- Isolated production image: `/health`, `/health/ready`, `/dashboard/` each returned HTTP 200; database readiness was against disposable PostgreSQL; container health was `healthy`; Docker graceful stop completed.
- Dashboard JavaScript parsed successfully.
- No AWS deployment, production connection, or authenticated end-to-end business demonstration was performed.

## Outstanding limitations and release gates

1. PostgreSQL RLS is absent; complete the ADR-009 implementation and per-table pooled-connection tests before pilot.
2. The purchase-order provider is mock-only; implement provider idempotency and status reconciliation against a reviewed provider contract before external actions.
3. Local filesystem document/model storage needs production object storage, encryption, backup, retention, and restore testing.
4. Monitoring is in-process and does not provide centralized alerting, provider health, backlog, or operational recovery objectives.
5. No independent security alert stream for authentication/authorization failures was demonstrated; routine HTTP access logs are not a durable incident record.
6. Full runtime business acceptance across two tenants and the Module 7–11 lifecycle remains unrun; the LLM path depends on local/provider availability.
7. The migration rehearsal uses synthetic records from the expected `b8d42e1c4f90` schema. It does not prove equivalence for a specific existing database; the original Module 2 bridge provenance is unresolved, and the data-sensitive Module 7–9 legacy transitions need dedicated populated fixtures.
8. CI has been updated but has not run on this local diff. Verify hosted runner results before merging.
9. No license is declared; repository owner must choose a license before reuse/redistribution expectations are set.
10. Dependency lock pins versions but has no artifact hashes. No advisory-database vulnerability scan was run; review the lock with the repository's approved dependency scanner before merge and establish an update cadence.
11. AWS remains proposed and undeployed. See [AWS gaps](AWS_PRODUCTION_READINESS_GAPS.md).

## Files changed and repository state

Application changes are in `backend/app/api/routes/`, `backend/app/decisions/service.py`, and new `backend/app/identity/authorization.py`; tests changed in three existing test files. Repository/release changes include `.github/workflows/modules-10-12-ci.yml`, `.gitignore`, new `README.md`, production Docker/Compose files, dependency lock files, ADR-009, and the release reports. `.DS_Store` is staged for removal from Git tracking; the local file remains present.

Initial state was clean at `17fa56d2bd09e53b93c2d2328924b41a10ddd1ef`. No pre-existing user changes were present to overwrite. Final status is branch `main` at the same HEAD: one staged deletion (`.DS_Store`), 14 unstaged modified tracked files, and 15 untracked files (README, production runtime/lock files, authorization helper, ADR-009, and eight release reports). The local `.DS_Store` file remains present. Changes are uncommitted and unpushed.

## Repository owner decisions

- **Branch protection:** for `main`, require pull requests, require at least one approval, require both `test` and `production-container` status checks, require checks to be current with the base branch, require conversation resolution, block force pushes and branch deletion, and apply the rules to administrators. No GitHub settings were changed.
- **License:** no license is declared. The owner must choose an approved license (for example, MIT or Apache-2.0 for permissive reuse, GPL-3.0 for copyleft, or a proprietary/no-grant position) before adding a license file. No license was invented.

## Verdict rationale

**READY FOR CONTROLLED DEMONSTRATION** is supported by regression coverage, synthetic populated migration evidence, and isolated container health checks. It is not a limited-pilot or production verdict because RLS, production storage/recovery/monitoring, complete runtime acceptance, real provider reconciliation, and CI on this diff remain open.
