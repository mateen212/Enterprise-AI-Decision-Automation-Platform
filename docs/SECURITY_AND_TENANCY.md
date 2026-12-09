1. Threat Model — assets, trust boundaries, threat actors, attack scenarios, and mitigations.
2. Authentication — registration policy, login, password hashing, JWT lifecycle, token validation, account/tenant status checks.
3. Tenant Isolation — tenant context derivation, database constraints, API isolation, file storage, vector search, caches, logs, and integrations.
4. RBAC — roles, permissions, resource-level authorization, approval permissions, and least privilege.
5. Secrets Management — environment variables, secret references, rotation, access controls, and prohibited secret storage.
6. Audit — events to record, actor identity, timestamps, tenant IDs, correlation IDs, immutability, and access controls.
7. Data Retention — retention periods, deletion, archival, backups, and tenant offboarding.
8. Fail-Closed Rules — behavior during authentication, authorization, database, policy, model, integration, and audit failures.