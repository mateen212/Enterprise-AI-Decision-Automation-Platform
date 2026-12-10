# Baseline Audit — Enterprise AI Platform

**Audit point:** 2026-12-10  
**Repository:** `mateen212/Enterprise-AI-Decision-Automation-Platform`  
**Branch / HEAD:** `main` / `17fa56d2bd09e53b93c2d2328924b41a10ddd1ef`

## Scope and evidence

This is the pre-remediation baseline for the release-hardening work. The local Git checkout was inspected before changes: `git status --short --branch` reported `main...origin/main` with no staged, unstaged, or untracked paths; `git diff --stat` and `git diff --cached --stat` were empty. The repository has no `AGENTS.md` instruction file. No application files have been modified for this work yet. The actual `.env` and `sds.txt` were not inspected.

The current GitHub Actions run `48608357925` is completed successfully for this exact HEAD. Its visible job steps include settings validation, disposable PostgreSQL migration upgrade, JavaScript syntax validation, and the test suite. The run metadata available in this audit did not include a numeric pytest summary, so this report does not claim a test count. No local tests or migrations were run during this baseline inspection.

## Repository shape

The repository is a Python/FastAPI modular monolith under `backend/app`, a static HTML/JavaScript dashboard under `frontend`, Alembic migrations under `backend/migrations`, a Docker Compose development setup, and architecture, ADR, workflow, module, and review documents under `docs`. The implemented API includes identity, request, imports/ETL, integrations, knowledge retrieval, ML, LLM analysis, workflow, decision/approval, mock automation, audit, monitoring, dashboard, and health endpoints.

There is no root `README.md`. `.DS_Store` is tracked by Git. `.gitignore` excludes `.env` and local artifact contents and keeps `.env.example`; it does not exclude `.DS_Store`. The only GitHub Actions workflow is `.github/workflows/modules-10-12-ci.yml` (named “Platform tests”). There is no declared root license file in the tracked file inventory.

## Verified existing capabilities

- JWT authentication validates active users and active tenants in `backend/app/identity/dependencies.py`; the tenant dependency derives tenant ID from the authenticated user.
- Security-sensitive settings validate JWT key format/entropy and integration TLS mode in `backend/app/core/config.py`.
- Decision policy mutation routes require tenant admin. Policy rules are evaluated deterministically in the decision service.
- Request payloads, policy versions, ML evidence timestamps, and workflow state have persisted checks in the existing Module 7–9 code and migrations.
- Manual approval resolution revalidates tenant/user and separation-of-duties conditions in the decision service; the Module 9 mock executor rechecks decision/policy authority and persists action history.
- Correlation IDs are propagated by application middleware, and audit/health/metrics routes exist.
- CI uses a PostgreSQL 17 pgvector service and performs a migration upgrade before `pytest`; the current run metadata reports success.

These are code-path observations, not a claim that the complete runtime lifecycle or production controls have been verified.

## Release-critical findings

### Critical: decision and approval object reads are tenant-wide

`backend/app/api/routes/decisions.py` exposes `GET /api/v1/decisions/{decision_id}` and `GET /api/v1/approvals` with only the authenticated tenant dependency. The decision endpoint returns request ID, outcome, rule version, and explanation; the approval list returns request/decision IDs, assignee, comments, and lifecycle fields. No request-owner, assigned-approver, evaluator, or admin authorization is applied at these read boundaries. Tenant filtering is present in the service lookup, but tenant membership alone is too broad for this data.

### Critical: request owner can trigger privileged evaluation

`POST /api/v1/decisions/purchase/{request_id}` accepts any authenticated user. `evaluate_purchase_decision` explicitly accepts the request submitter as an authorized actor (as well as `admin` and `decision_evaluator`). Since the evaluation can return automatic approval under the active policy, an owner can cause their own request to be automatically approved. This is a separation-of-duties defect, even though manual self-approval is separately prohibited.

### High: RLS is absent

`backend/app/db/session.py` configures a pooled SQLAlchemy engine and ordinary sessions; no transaction-scoped tenant context or PostgreSQL Row-Level Security was found. Data separation therefore relies on application query predicates. The audit/deployment phase must decide whether RLS can safely be added with the current pooled-session and migration architecture. Until then, do not describe database-level tenant isolation as implemented.

### High: production container configuration is not hardened

`backend/Dockerfile` uses a root user and starts Uvicorn with `--reload`. Dependency installation uses a floating package set from `backend/requirements.txt` and no lock file was found. `docker-compose.yml` is a local development configuration with bind mounts and host port exposure; it must not be represented as a production deployment configuration.

### High: decision and approval list authorization is not the only broad read surface

The audit must review associated tenant-wide reads including policy disclosure, workflow runs/tasks, automation action history, integration metadata, ML records, and audit/monitoring routes. Audit and metrics currently check for `admin` or `auditor`, but an auditor role catalogue/grant path needs verification before claiming that role is explicitly established.

## Incomplete capabilities and limitations

- The intended purchase-request lifecycle is split across explicit API calls; workflow execution reaches `ready_for_decision`, while the `evaluate_workflow_decision` helper is not referenced by the workflow execution code found in the repository. End-to-end orchestration is therefore not yet demonstrated.
- The purchase-order action provider is mock-only. The existing reconciliation path does not establish safe reconciliation against a real external provider after uncertain outcomes.
- Audit storage is application/database-backed; no independent immutable export or retention system is present in the local repository evidence.
- Metrics are in-process request counters. Queue backlog and robust provider health, latency/error alerting, and tenant operational dashboards are not demonstrated.
- Knowledge documents and model artifacts use local filesystem storage; production-grade object storage and backup controls are not implemented here.
- PostgreSQL RLS is absent. Populated migration rehearsal and full runtime/business acceptance have not been run during this baseline.
- The architecture documents describe some intended design choices that differ from implementation: implemented state-machine orchestration and static HTML/JavaScript dashboard rather than the originally contemplated LangGraph and Streamlit approach. These must remain documented deviations, not silent replacements.
- AWS architecture is proposed; this audit did not deploy or test AWS resources.

## Baseline migration and test inventory

The Alembic directory contains the initial schema and successive identity, ETL, retrieval, ML, analysis, workflow, Module 7–9 authorization/integrity, Module 10 audit, and Module 11 improvement revisions. The latest migration file in the repository is `f11a10d4f221_module_11_model_improvement.py`; its declared parent is `e10a10d4f221`. The source history includes several revisions affecting the same Modules 7–9 authorization/payload lineage, so the complete chain and populated upgrade path require disposable PostgreSQL verification.

Tests present include identity/security, health, Modules 3–6 ETL/retrieval/integration, Modules 7–9 workflow/decision/automation, model metadata, migration prediction-payload authority, and Modules 10–12 tests. The CI command is `python -m pytest -q -p no:cacheprovider backend/app/tests`, after `python -m alembic upgrade head`, against the workflow's disposable PostgreSQL service. Current GitHub run success is verified from Actions run/job metadata; no local test results or numeric count are asserted here.

## Architecture and deployment baseline

The required source architecture set is present: `docs/MASTER_BLUEPRINT.md`, seven architecture documents under `docs/architecture/`, eight ADRs under `docs/decisions/`, and module documentation for Modules 3–12. The implementation uses FastAPI, SQLAlchemy, PostgreSQL/pgvector, static JavaScript, a mock purchase-order adapter, and an Ollama boundary configurable by environment. The local Docker Compose file starts API and PostgreSQL services; the API health check depends on database readiness. No production-specific Docker target, root README, or production deployment evidence was established in this baseline.

## Planned work after baseline

1. Correct object-level decision/approval retrieval and privileged-evaluation authorization, with regression tests.
2. Review tenant boundaries across files, integrations, ETL, ML, workflow, audit, monitoring, and dashboard; document RLS design/decision.
3. Review provider-neutral automation semantics and test mock failure/reconciliation behavior without live integrations.
4. Review audit and model governance, deployment configuration, CI coverage, repository hygiene, migrations, and runtime using only disposable resources.
5. Produce the requested release reports and a verdict tied to observed evidence.

No production readiness claim is made by this baseline.
