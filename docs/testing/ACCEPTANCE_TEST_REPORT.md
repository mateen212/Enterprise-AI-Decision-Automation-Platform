# Final Local Acceptance and Regression Report

**Updated:** 2026-12-15 (Asia/Karachi); full-suite run below was performed 2026-12-13.
**Repository:** `/Users/dev/projects/enterprise-ai-platform`  
**Scope:** final local source, isolated PostgreSQL, AI/RAG, and deployment-preparation checks. No AWS deployment.

## Test environment and safety

- Test PostgreSQL: newly created PostgreSQL 17 container with pgvector 1.0.0 on an internal-only Docker network, tmpfs data directory, no published port, and no persistent volume. The test runner root was read-only; its temporary directory and model-artifact output were isolated in tmpfs. The existing local embedding cache was mounted read-only with offline flags; no model download or external service was used.
- A non-empty `M3_TEST_DATABASE_URL` was set for the full suite and pointed only to that disposable database. No `.env` or secret value was read.
- All Alembic revisions were applied from an empty database. Read-only revision verification returned `d2471c9e83aa`; extension verification returned vector `1.0.0`.
- The persistent development database and volume were neither queried nor modified. Existing acceptance and persistent containers were left running. The disposable test container/network created for the suite were removed afterward.
- Database-backed test cases use the disposable PostgreSQL URL. The suite also contains isolated unit/service tests; “294 passed” does not mean every individual test used PostgreSQL.

## Full suite

Exact pytest invocation executed inside the disposable test runner:

```sh
python -m pytest -q -p no:cacheprovider -c /workspace/pytest.ini /workspace/backend/app/tests
```

**Latest result:** `294 passed, 4 warnings in 84.02s`; exit code **0**; 0 skipped. This supersedes the earlier 289-test result below and in prior reports.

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

The latest full run included the PostgreSQL test that exercises the real cached embedding encoder and tenant-filtered pgvector search. The earlier dedicated invocation below is separate historical evidence:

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
- `node --check frontend/app.js`, `bash -n scripts/aws/build-production-image.sh scripts/aws/push-image-to-ecr.sh`, `terraform -chdir=infra/terraform init -backend=false`, `terraform -chdir=infra/terraform fmt -check -recursive`, `terraform -chdir=infra/terraform validate`, `git diff --check`, Python AST parsing (123 files), production Compose config parsing, and Terraform IAM-template regression tests passed. Terraform provider 6.75.0 is locked with checksums. No Terraform plan or apply ran.
- No Docker production image rebuild was run in this continuation. AWS runtime and infrastructure behavior remain unverified.

## AI and workflow evidence boundaries

- Purchase-risk ML is the only trained workflow model. Existing tests cover training/evaluation/approval/activation, checksum verification and prediction; generated synthetic metrics are not real-world performance evidence.
- Five other request categories use deterministic classification/policy logic, not trained ML predictions.
- RAG was genuinely exercised in the dedicated local PostgreSQL test above.
- Ollama was unreachable at the configured local endpoint during this continuation. No LLM analysis was produced. Bedrock Converse and status tests use mocks only.
- S3 adapters use fake Boto3 clients. No AWS account, S3 bucket, task role or Bedrock model was contacted.
- Existing synthetic browser acceptance is recorded in `../release/BROWSER_BASED_FULL_PROJECT_ACCEPTANCE_REPORT.md`. The latest browser inspection showed the dashboard login form; the user said they could not sign in. Updated dialogs and post-login workflow actions remain unverified.
- Real ERP, payment, HR, accounting, support and incident actions remain mock-only.

## Result

Local regression and a real cached-model pgvector retrieval passed. Current evidence supports further controlled browser testing and independent Terraform/security review; it does not establish production or limited-pilot readiness.

## Final pre-deployment verification addendum — 2026-12-15

### Fresh disposable PostgreSQL regression

The suite used a newly created internal-only Docker network and a new `pgvector/pgvector:pg17` container. PostgreSQL data lived only in tmpfs; there was no host port or named volume. The read-only runner used the existing API test image and read-only mounts of the source, Terraform policy templates, and local embedding cache. It had network access only to the isolated test database. Cleanup removed only the container and network created for this run. The persistent development DB and existing acceptance DB were not queried or modified.

The database upgraded from empty through every migration to `d2471c9e83aa`; `vector` reported version `1.0.0`. It remained at that head after testing.

Exact passing command inside the disposable runner:

```sh
python -m pytest -q -p no:cacheprovider -c /workspace/pytest.ini /workspace/backend/app/tests
```

**Result:** `294 passed, 4 warnings in 84.02s`; exit code **0**; no skipped tests.

The four warnings were three PyO3 deprecations (`Backend`, `BuildLayout`, `DigestAlgorithm`) and one Starlette deprecation for `HTTP_422_UNPROCESSABLE_ENTITY`.

The first full-suite attempt after migration had `291 passed, 3 failed, 4 warnings in 83.80s` because the isolated runner used its read-only default model-artifact path and two new TLS tests compared raw paths against URL-encoded query values. The runner was configured to write only under `/tmp`; the tests now parse the SQLAlchemy URL and compare query values. The rerun passed. An earlier setup attempt stopped before migration because a synthetic test JWT did not meet the entropy validator; the disposable resources were cleaned up.

### Terraform, TLS, browser and AWS boundary

`terraform -chdir=infra/terraform init -backend=false`, recursive `fmt -check`, and provider-backed `validate` passed with Terraform 1.17.3 and AWS provider 6.75.0. `.terraform/` is ignored; `.terraform.lock.hcl` is tracked at the current `main` HEAD (`db0e91718b83764797269e8aa89e02dfa4d6c2a0`). No plan, AWS identity query, apply, upload, or AWS call occurred.

Production API and migration tasks use `sslmode=verify-full` and `/app/certs/rds-global-bundle.pem`; the production image fetches and parses the official Amazon RDS global bundle at build time. TLS URL construction and required-CA behavior are covered by unit tests. A live RDS certificate/hostname handshake has not been tested.

The browser remained at the sign-in screen. No credentials were inspected or entered and no UI mutations occurred. Updated frontend dialogs and authenticated controls remain browser acceptance blockers.
