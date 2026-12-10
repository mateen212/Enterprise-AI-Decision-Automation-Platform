# ADR-007: Local Compose first, AWS deployment documented separately

- Status: Accepted
- Date: 2026-12-10
- Context: Development needs reproducible local services; no cloud target has been approved or provisioned.
- Options: Local Compose only; immediate cloud infrastructure; document a candidate cloud topology.
- Decision: Preserve Compose for local development and document ECS/Fargate plus RDS as a proposed AWS topology without provisioning infrastructure.
- Consequences: No cloud cost or deployment claim is implied. Filesystem persistence, pgvector version, identity, networking, secrets, backup, and scaling remain deployment design gates.
