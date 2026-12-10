# ADR-003: PostgreSQL and pgvector for transactional and retrieval data

- Status: Accepted
- Date: 2026-12-10
- Context: Purchase state needs relational constraints; initial retrieval needs vector similarity.
- Options: Separate vector database, hosted search, PostgreSQL with pgvector.
- Decision: Use PostgreSQL/pgvector for transactional records and tenant-filtered vector search.
- Consequences: One operational datastore and migration path; extension/version compatibility and vector workload contention must be measured. SQLite is not the integration test backend.
