# Runtime Acceptance Report

**Acceptance date:** 2026-12-11

## Runtime checks performed

- Built `enterprise-ai-platform:release-candidate` from `backend/Dockerfile.production` for Linux amd64 using the pinned Python 3.13 base digest and production dependency lock. Build completed; `pip check` reported no broken requirements. The final build completed without the original constant-platform warning.
- `docker compose -f docker-compose.production.yml config --quiet` passed with synthetic required values.
- Started the built image as a non-root process with a read-only root filesystem, dropped capabilities, no-new-privileges, ephemeral writable paths, and only the disposable PostgreSQL 17 test database.
- Observed `/health` **200**, `/health/ready` **200** with `database=connected`, `/dashboard/` **200**, and container health `healthy`.
- Container logs showed startup and health/dashboard request lines only; no secret values were emitted. Docker stop completed with the default SIGTERM grace period.

## Not demonstrated

- The production Compose service itself was validated, but not started as a Compose stack. The API-only configuration expects an externally managed PostgreSQL database and persistent volumes.
- No authenticated purchase request was driven through workflow, ML, knowledge, LLM, decision, manual approval, automation, feedback, model promotion/rollback, audit, and dashboard as one runtime scenario.
- No local LLM was configured for this acceptance run; provider unavailability, invalid artifacts, database outage, and audit failure were not injected here. Unit/API/PostgreSQL tests cover selected failure cases but are not equivalent to this runtime matrix.
- No AWS service or production identity system was contacted.

## Result

Container startup, database readiness, liveness, dashboard serving, and graceful stop are runtime-verified on a disposable environment. End-to-end business acceptance remains partial.
