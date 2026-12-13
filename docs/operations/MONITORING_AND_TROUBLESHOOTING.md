# Monitoring and troubleshooting

## Local application

- `/health/live` reports process liveness; `/health/ready` checks database readiness.
- The API container writes logs to standard output. Local Compose may show them with `docker compose logs --follow api`; check the selected Compose project before querying containers.
- The dashboard's provider status is metadata/health information. It does not prove a model inference succeeded.
- LLM calls have a configured timeout. Ollama status checks `/api/tags`; Bedrock status uses control-plane metadata for a foundation model or inference profile. A failed status or analysis is returned as unavailable; it is not converted to a decision.
- Embedding execution uses the cached `sentence-transformers/all-MiniLM-L6-v2` model and 384-dimensional normalized vectors. `EMBEDDING_LOCAL_FILES_ONLY=true` prevents runtime model downloads and turns a cache miss into an explicit unavailable error.

## AWS demonstration

Terraform configures 30-day CloudWatch log retention, ECS/RDS CPU alarms, and SNS email delivery. Confirm the SNS subscription by email after provisioning. The AWS Budget has actual/forecast notifications, but cannot stop charges. These are only basic signals: there is no configured alert for request failures, provider errors, queue age, audit anomalies, S3 failures, DB connections, ALB 5xx/latency, or tenant-isolation events.

Operator checks:

1. Check ECS service desired/running count and stopped task exit codes.
2. Check `/health/ready` through the HTTPS URL and the ALB target health.
3. Check the CloudWatch API and migration log streams for sanitized failures and migration completion.
4. Check RDS CPU, connections, storage, freeable memory, backup status and recent events.
5. Check Bedrock provider status and one approved synthetic analysis only after enabling the selected model. Bedrock invocation has a token cost.
6. Check S3 object count, request errors, retention/versioning and bucket access; never infer correctness from a successful upload alone.
7. Track actual costs by tags and service each day during a demo. The budget threshold is not a hard stop.

## Common failure paths

| Symptom | Check | Safe response |
|---|---|---|
| ECS task fails to start | Secret values/JSON keys, ECR image architecture, task execution-role access, subnet route and logs | Keep desired count at zero, correct the documented configuration, then deploy a new immutable image/task definition. Do not copy credentials into task literals. |
| Readiness is unhealthy | DB host/port, RDS SG source, TLS settings, migration head, database role grants | Stop rollout and inspect protected logs; do not open RDS to the internet. |
| `vector` missing | migration task exit code and migration head | Run the authorized migration task once; do not create extension manually in a different DB. |
| Document unavailable | tenant/document metadata, S3 object key, task-role prefix policy, bucket region and object version | Fail closed and repair storage through the authorized application/operator path. Do not broaden bucket access. |
| Model artifact unavailable | tenant-scoped S3 key and persisted SHA-256 | Do not deserialize an unchecked or modified model. Reconcile a trusted artifact through model governance. |
| Embedding unavailable | image includes model files; correct model ID and offline cache; dimensions remain 384 | Rebuild the image using the explicit model preparation step. Do not add runtime internet access. |
| Bedrock status unavailable | selected region/model or inference profile, access grant, exact IAM ARN and quotas | Correct the approved provider config. Do not widen IAM to `Resource: "*"`. |
| Ollama unreachable | it runs on the same local host or a permitted private endpoint and `/api/tags` lists exact model | Ollama on a developer laptop is not reachable from ECS. Use the approved AWS provider or a separately designed private inference service. |
| Unexpected database authorization failure | migration task success, app role grants, table defaults and runtime secret username | Run the restricted role provisioning through the migration task after review; never use the RDS master account in the web service. |

## Incident boundaries

Preserve logs and database snapshots. Do not turn on SQL parameter logging, include prompt/request bodies in production logs, expose cross-tenant records to diagnose a tenant issue, or retry a non-idempotent external action. Current purchase-order action is mock-only. Restore and rollback steps are in [`BACKUP_AND_RECOVERY_RUNBOOK.md`](BACKUP_AND_RECOVERY_RUNBOOK.md) and [`AWS_DEPLOYMENT_GUIDE.md`](../deployment/AWS_DEPLOYMENT_GUIDE.md).
