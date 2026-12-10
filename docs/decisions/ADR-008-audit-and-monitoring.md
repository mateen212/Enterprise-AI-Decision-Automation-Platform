# ADR-008: Append-oriented audit and bounded initial metrics

- Status: Accepted
- Date: 2026-12-10
- Context: Operators and reviewers need correlated request evidence without unbounded metric cardinality or sensitive payload logs.
- Options: Application DB audit only; external event pipeline; DB audit plus structured logs and bounded process metrics.
- Decision: Store typed/redacted tenant audit events in PostgreSQL, block ordinary DB row mutation, emit correlation-aware structured request logs, and expose bounded in-process HTTP counters.
- Consequences: Useful initial review evidence with low operational complexity; privileged DB operators can still alter stored records and metrics are neither durable nor distributed. Production needs independent audit export and a central metrics backend.
