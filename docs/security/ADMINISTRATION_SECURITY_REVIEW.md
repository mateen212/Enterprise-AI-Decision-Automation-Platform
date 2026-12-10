# Administration Security Review

## Implemented controls

- Separate platform-admin table and platform-scoped JWT claim; tenant auth rejects platform claims.
- One-time platform bootstrap requires an operator secret of at least 32 characters and an idempotency marker enforced by a unique constraint.
- Platform operations require an active platform-admin row. Tenant operations require current tenant `admin` role and derive tenant ID from the authenticated user.
- Tenant suspend status is checked for every tenant token use; user suspension also invalidates existing tokens.
- Tenant and user object lookups include tenant ID. Invitations are random, expire, are hashed at rest, and are consumed once.
- Last active tenant-admin protection and self-role-change/self-suspension checks exist.
- Policy decisions remain deterministic; model and LLM outputs do not grant authorization.
- Platform and tenant administration operations append audit events. Invitation secrets are not audit metadata.

## Verification performed

`backend/app/tests/test_platform_administration.py`: 4 focused tests passed at the latest H-specific run (full run below includes these). The full suite on disposable PostgreSQL 17/pgvector after G/H additions and migration `d2471c9e83aa`: 191 passed, 4 warnings, exit 0. Existing tests cover tenant request, policy, knowledge, decision, approval, and automation isolation/security scenarios. JavaScript syntax checks passed.

## Gaps and residual risk

- No email provider or secure password recovery delivery exists; invitation tokens must be delivered out of band. A token displayed on the authenticated admin page can be copied by an authorized operator; upstream request/response body logging must be disabled.
- No login rate limit, MFA, identity federation, or platform-admin suspension UI.
- Tenant user action/audit view and platform audit retention/export are incomplete.
- RLS is deliberately deferred; tenant isolation remains application-enforced. See ADR-009.
- Upload scanning and durable object storage are absent.
- Integration administration is partial; integration form/testing is not proof of production connectivity.
- Two-tenant UI acceptance has not yet been demonstrated end-to-end; API and unit coverage are not equivalent to browser acceptance.
