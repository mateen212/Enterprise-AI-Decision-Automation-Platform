# Final Local Acceptance and Regression Report

**Date:** 2026-12-13 (Asia/Karachi)  
**Repository:** `/Users/dev/projects/enterprise-ai-platform`  
**Scope:** final local source, isolated PostgreSQL, AI/RAG, and deployment-preparation checks. No AWS deployment.

## Test environment and safety

- Test PostgreSQL: newly created PostgreSQL 17 container with pgvector 1.0.0 on an internal-only Docker network, tmpfs data directory, no published port, and no persistent volume.
- A non-empty `M3_TEST_DATABASE_URL` was set for the full suite and pointed only to that disposable database. No `.env` or secret value was read.
- All Alembic revisions were applied from an empty database. Read-only revision verification returned `d2471c9e83aa`; extension verification returned vector `1.0.0`.
- The persistent development database and volume were neither queried nor modified. Existing acceptance and persistent containers were left running. The disposable test container/network created for the suite were removed afterward.
- Database-backed test cases use the disposable PostgreSQL URL. The suite also contains isolated unit/service tests; “289 passed” does not mean every individual test used PostgreSQL.

## Full suite

Exact pytest invocation executed inside the disposable test runner:

```sh
python -m pytest -q -p no:cacheprovider -c /app/pytest.ini /app/backend/app/tests
```

**Result:** `289 passed, 4 warnings in 59.65s`; exit code **0**; 0 skipped.

Warnings observed:

1. PyO3 deprecation: `builtins.Backend` defines multiple `Py_tp_repr` slots.
2. PyO3 deprecation: `builtins.BuildLayout` defines multiple `Py_tp_repr` slots.
3. PyO3 deprecation: `builtins.DigestAlgorithm` defines multiple `Py_tp_repr` slots.
4. Starlette deprecation in `test_real_postgres_retry_requires_upload_and_is_concurrency_safe`: `HTTP_422_UNPROCESSABLE_ENTITY` should be replaced with `HTTP_422_UNPROCESSABLE_CONTENT`.

The full suite includes identity/intake, policy and workflow lifecycle, complaint security/audit, financial and domain workflows, CSV mapping, model governance, knowledge/provider adapters, migrations and PostgreSQL integration tests. Examples of relevant coverage are:

- `test_customer_complaint_workflow.py`: policy match/evidence, stale policy, owner/cross-tenant denial, audit success/failure, escalation, state transitions, dashboard action source behavior.
- `test_financial_transaction_workflow.py`: tenant policy, required independent review, stale evaluation, idempotent mock action, API lifecycle.
- `test_domain_workflows.py`: employee/invoice/operational lifecycle, role/tenant denial, invoice information request, idempotency.
- `test_purchase_request_workflow.py` and `test_decision_and_approval_authorization.py`: staged purchase workflow, authorization, duplicate/concurrent execution and approval rules.
- `test_data_ingestion_and_integrations.py`: six-category CSV mapping/validation/tenant isolation and real PostgreSQL import/rollback tests.
- `test_knowledge_ml_llm_postgres.py`: PostgreSQL vector search, RAG, tenant filtering, model prediction/analysis scope, concurrent model activation.
- `test_knowledge_ml_llm.py`: fake-client S3 read/write/delete/metadata and model artifact checksum tests; Ollama and Bedrock adapter behavior.

This suite is local regression evidence, not proof that all six full business lifecycles were individually exercised against PostgreSQL or through the browser.

## Actual embedding and RAG check

Exact dedicated test:

```sh
python -m pytest -q -p no:cacheprovider -c /app/pytest.ini /app/backend/app/tests/test_knowledge_ml_llm_postgres.py::test_postgres_rag_uses_real_local_embeddings_and_tenant_filter
```

**Result:** `1 passed, 3 warnings in 15.52s`; exit code **0**. This used the locally cached `sentence-transformers/all-MiniLM-L6-v2` model with offline flags; generated real 384-dimensional vectors; persisted/retrieved synthetic text through PostgreSQL/pgvector; and verified tenant filtering. No model download or external retrieval was used.

## Focused regressions and non-test validation

- Focused source/SQLite selection: `86 passed, 4 skipped, 3 warnings in 13.86s`; exit code 0. The 4 skips were PostgreSQL-only tests because that focused invocation had an empty database URL. This earlier result is superseded for PostgreSQL coverage by the full run above.
- Production Compose parse (no services started), using only dummy local values and an empty env file:

```sh
DATABASE_URL='postgresql+psycopg://acceptance:synthetic@127.0.0.1:5432/acceptance' JWT_SECRET_KEY='0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef' docker compose --env-file /dev/null -f docker-compose.production.yml config --quiet
```

Exit code 0.
- `node --check frontend/app.js`, `bash -n scripts/aws/build-production-image.sh scripts/aws/push-image-to-ecr.sh`, `terraform fmt -check -recursive infra/terraform`, `git diff --check`, Python syntax compilation without bytecode output, and representative S3/Bedrock IAM template JSON substitutions: passed after final documentation corrections.
- No Docker production image rebuild was run in this continuation. Terraform `init`, `validate`, `plan`, and `apply` were not run; the AWS provider was not downloaded. AWS runtime and infrastructure behavior remain unverified.

## AI and workflow evidence boundaries

- Purchase-risk ML is the only trained workflow model. Existing tests cover training/evaluation/approval/activation, checksum verification and prediction; generated synthetic metrics are not real-world performance evidence.
- Five other request categories use deterministic classification/policy logic, not trained ML predictions.
- RAG was genuinely exercised in the dedicated local PostgreSQL test above.
- Ollama was unreachable at the configured local endpoint during this continuation. No LLM analysis was produced. Bedrock Converse and status tests use mocks only.
- S3 adapters use fake Boto3 clients. No AWS account, S3 bucket, task role or Bedrock model was contacted.
- Existing synthetic browser acceptance is recorded in `../release/BROWSER_BASED_FULL_PROJECT_ACCEPTANCE_REPORT.md`. The browser was signed out when this continuation resumed, so the latest dialog UI and post-login six-workflow browser actions remain unverified.
- Real ERP, payment, HR, accounting, support and incident actions remain mock-only.

## Result

Local regression and a real cached-model pgvector retrieval passed. Current evidence supports further controlled browser testing and independent Terraform/security review; it does not establish production or limited-pilot readiness.
