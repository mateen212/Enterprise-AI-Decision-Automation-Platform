# ADR-001: Tenant identity and data isolation

- Status: Accepted
- Date: 2026-12-10
- Context: Requests, evidence, decisions, and actions belong to separate organizations.
- Options: Shared schema with tenant keys; schema/database per tenant; database row-level security.
- Decision: Use a shared PostgreSQL schema with tenant-scoped queries, composite constraints where appropriate, and tenant derived from authenticated identity. The application currently does not enable PostgreSQL RLS.
- Consequences: Simpler migrations and operations, but every query and storage integration must preserve tenant filters. Add RLS or stronger isolation only with a separate migration and threat review.
