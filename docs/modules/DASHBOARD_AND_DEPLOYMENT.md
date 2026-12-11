# Module 12: Dashboard and Deployment

## Dashboard

The dashboard is a same-origin static HTML/CSS/JavaScript application served at `/dashboard/` by FastAPI. The tenant workspace and platform administration page use a shared responsive design system in `frontend/styles.css` and distinct sign-in and application shells. The tenant workspace exposes tenant-visible request lists and lifecycle details, human approval controls, audit timelines for administrators/auditors, verified feedback entry for authorized reviewers, model snapshot/training/review/activation/drift controls, workflow event/task inspection, tenant-scoped RAG search, CSV preview/import/history, and local LLM provider status and analysis. Administrators can submit a synthetic initial-model dataset in local development; a separate reviewer and explicit activation remain required. Platform administration exposes organization provisioning, tenant status management, and platform activity. It keeps bearer tokens in page memory only. The APIs remain the authorization boundary; hidden UI controls are not security controls.

The interface has no frontend build tool, persistent browser token storage, or client-side business authorization. Sidebar buttons switch between exclusive views; inactive view content is hidden, so scrolling cannot move into another view. It displays summaries and lifecycle evidence, not full request payloads or raw audit metadata. Shared components use system font fallbacks and inline SVG icons; the interface does not load remote scripts, fonts, or images. See `frontend/README.md` for file responsibilities, interaction areas, responsive behavior, and local checks.

## Local container deployment

`docker-compose.yml` provides the existing API and PostgreSQL development services. The API image copies `frontend/` into the application image. The API healthcheck calls `/health/ready`. Local volume configuration is for development; the compose file is not a production deployment specification.

## Cloud path (proposed, not deployed)

A reasonable AWS deployment is an ECS/Fargate service behind an Application Load Balancer, private RDS for PostgreSQL with pgvector support, private subnets with controlled egress, Secrets Manager/Parameter Store, encrypted backups, and CloudWatch logs/alarms. This repository currently contains no Terraform or CloudFormation deployment for that design, no autoscaling policy, and no production secrets/network configuration. Do not apply infrastructure based on this description alone.

AWS references (verify engine/version and region before design approval): [RDS PostgreSQL extension compatibility](https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-extensions.html), [ECS outbound networking](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/networking-outbound.html), [ECS/Fargate pricing](https://aws.amazon.com/ecs/pricing/), [RDS for PostgreSQL pricing](https://aws.amazon.com/rds/postgresql/pricing/).

## Cost and operations

Material cost drivers include Fargate CPU/memory and runtime, RDS instance/storage/IO/backups, outbound transfer/NAT, log retention, and separately hosted model inference. No price estimate is included because region, utilization, retention, and engine choices are not specified. Use an AWS calculator and workload measurements before budgeting.

## Local smoke and CI

The API image serves the UI and its API; a separate frontend container is not needed. A developer can run `node --check frontend/app.js` without dependencies, validate Compose with `docker compose --env-file .env.example config --quiet`, and use the repository's PostgreSQL integration tests only against a disposable `m3_test` service. The Compose database volume is persistent and must not be used as the pytest target. The GitHub Actions workflow provisions an isolated pgvector service, upgrades its schema, checks the dashboard script, and runs the Python suite. It uses synthetic test credentials and does not deploy or access production.

The repeatable synthetic model demonstration is `test_candidate_training_requires_independent_approval_and_drift_never_deploys` in `backend/app/tests/test_audit_monitoring_and_model_governance.py`: it creates verified synthetic requests, snapshots a dataset, trains/evaluates candidates, requires a distinct reviewer, activates and rolls back versions, and verifies drift does not move the deployment pointer. It is not a demonstration of live purchase-order integration or live Ollama completion.
