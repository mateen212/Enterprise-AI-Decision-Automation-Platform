# User and RBAC Controls

## Identity scopes

Tenant users and platform administrators are separate database identities and use distinct JWT scopes. Tenant dependencies reject platform-scoped tokens; platform dependencies accept only platform-scoped tokens whose administrator remains active. Tenant authentication joins the tenant and user records and rejects inactive users or suspended tenants, invalidating existing bearer tokens on the next request.

## Tenant user administration

Only a tenant `admin` can list users, create invitations, inspect invitation status, suspend/reactivate users, and assign roles. Tenant IDs come from the authenticated user, and target users are looked up with both user ID and tenant ID. Role assignment accepts only the documented allowlist. Self-role changes and self-suspension are rejected. The last active tenant administrator cannot be removed or suspended.

Invitation secrets are generated randomly, stored as SHA-256 hashes, expire after 48 hours, are consumed once, and are not returned by list APIs. Password setup uses the existing password hasher. Invitation delivery and password recovery email are not integrated.

## Separation of duties

The request/decision/approval services remain authoritative for self-approval prevention, evaluator roles, assigned approver rules, and automation reauthorization. User management does not bypass those services. Tenant administrators may manage the tenant role set; decision and approval services still evaluate the actor, request owner, current policy, and current role at the action boundary.

## Audit

Platform provisioning changes write separate platform audit events. Tenant invitations, status changes, and role changes append tenant-scoped audit events. Invitation tokens, passwords, and secret values are excluded from event metadata.

## Open controls

No rate limiting, identity federation, password reset delivery, platform-admin suspension UI, or database-enforced tenant RLS is currently implemented. See ADR-009 for the RLS threat model. Do not treat a hidden UI control as authorization; backend dependencies enforce these operations.
