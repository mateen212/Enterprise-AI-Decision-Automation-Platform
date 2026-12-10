# Tenant Onboarding Architecture

## Platform bootstrap and tenant provisioning

The first platform administrator is created once through `POST /api/v1/platform/bootstrap`. A 32+ character `PLATFORM_BOOTSTRAP_TOKEN` must be configured server-side. A unique database bootstrap marker prevents concurrent first-admin creation. There are no default credentials. Platform login uses `POST /api/v1/platform/login`; platform-scoped JWTs cannot be used as tenant tokens.

An authenticated platform administrator may create/list tenants and activate/suspend them. Tenant IDs are generated server-side. Tenant creation sets a unique slug, time zone and locale, then creates a 48-hour invitation for the initial tenant administrator. Only the SHA-256 token hash is stored. The raw random token is returned once to the authorized caller; no mail provider is currently configured. Deliver that token through an approved secure channel. Acceptance establishes a password and grants the existing tenant `admin` role. Tenant suspension is checked during authentication and invalidates existing tenant JWTs immediately.

## Tenant users

Tenant administrators can list users, invite a user with an allowlisted role, list invitation status, change account status, and replace roles for another user. Invitation acceptance creates the user account and role with a one-time token and password setup. A raw token is never persisted. The last active tenant administrator cannot be suspended or stripped of the `admin` role. Administrators cannot change their own roles or suspend their own account. Role checks continue to run against current database assignments, so role revocation takes effect on the next protected request.

Supported role names preserve current semantics: `admin`, `approver`, `decision_evaluator`, `auditor`, `model_reviewer`, `model_approver`, and `employee`. Ordinary employees may have no elevated role. Tenant administrators manage roles within their own tenant; platform administrators are separate identities, not assignable tenant roles.

## Limitations

- Email delivery and password recovery are not integrated; invitations require an approved out-of-band delivery path.
- No platform-admin user-management UI is available yet; Checkpoint J adds web surfaces.
- Tenant invitations return their token once in the response. Upstream reverse-proxy/body logging must be configured not to record request/response bodies.
- Authentication abuse throttling and identity-provider federation are not yet implemented.
- PostgreSQL RLS remains deferred per ADR-009; tenant access is application-enforced.
