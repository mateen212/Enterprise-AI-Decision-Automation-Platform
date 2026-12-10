# Administration Architecture

## Current implementation (Checkpoint G)

Platform administrator identity is stored separately from tenant users in `platform_admins`. Platform JWTs carry a `platform_admin` scope and are rejected by tenant authentication. Tenant API credentials cannot satisfy platform administrator dependencies. Tenant status is checked on every tenant-authenticated request, so suspension invalidates existing tenant tokens immediately.

The first platform administrator is bootstrapped through `POST /api/v1/platform/bootstrap` using a server-configured `PLATFORM_BOOTSTRAP_TOKEN`. Bootstrap is one-time, password-hashed, and protected against concurrent duplicate creation by a unique bootstrap marker. The token must be at least 32 characters and must be delivered through the operator's secret configuration. Never place it in source control, browser code, or logs. Platform login is `POST /api/v1/platform/login`; profile is `GET /api/v1/platform/me`.

Platform administrators can list tenants, create an active tenant with a generated or validated slug, time zone and locale, suspend a tenant, and reactivate it. Tenant creation creates a 48-hour, single-use first-administrator invitation. Only a SHA-256 hash of its random token is stored. The creation response returns the token once so the authorized operator can deliver it through an approved channel. No email delivery service is integrated. Invitation acceptance sets the initial password and grants the tenant `admin` role. Platform provisioning actions are written to the separate `platform_audit_events` table; invitation tokens and passwords are excluded from audit metadata.

The migration backfills existing tenant slugs deterministically, adds UTC/en defaults, and enforces a unique slug. A PostgreSQL-only server default supports legacy/raw inserts while application-created tenants use ORM defaults. The migration was rehearsed against an isolated restore of the prior populated database and retained all five tenant rows. Two subsequent forward migrations add a unique bootstrap marker and same-tenant inviter constraint. The persistent local database currently reports `d2471c9e83aa`.

## Boundaries and remaining work

- No platform administrator account is pre-created; configure a strong bootstrap token and create the account through the bootstrap API. No default credentials exist.
- `frontend/platform.html` and `frontend/platform.js` provide a platform login/bootstrap and tenant provisioning page. The tenant dashboard provides basic organization and user administration forms. Browser-based end-to-end onboarding acceptance has not been completed.
- Tenant invitation, role changes and user suspension APIs/UI exist with self-change and last-admin safeguards. Password recovery and a complete permission-management matrix are not implemented.
- The invitation token is returned to the authorized caller once; automated email delivery and token redaction at any upstream proxy require separate integration/configuration.
- A platform audit listing API exists. Customer business data is not exposed through platform tenant listing.
- AWS identity federation, rate limiting, recovery flows, and production secret delivery remain unimplemented.

## Verification evidence

- Full backend test suite after the three forward administration migrations: 191 passed, 4 warnings, exit 0 against disposable PostgreSQL 17/pgvector.
- Empty-chain and populated legacy-data migration rehearsals reached the administration migration chain; populated rehearsal retained five tenants with no null slug/settings fields. The latest database revision is `d2471c9e83aa`.
- `/health/ready` reports connected. Both the platform page and tenant dashboard returned HTTP 200 locally.
