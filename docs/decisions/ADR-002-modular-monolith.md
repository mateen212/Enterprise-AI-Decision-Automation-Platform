# ADR-002: Modular monolith for the first vertical slice

- Status: Accepted
- Date: 2026-12-10
- Context: The platform needs a complete purchase-request path before service boundaries and scale are known.
- Options: Microservices, serverless functions, modular monolith.
- Decision: Keep capabilities in FastAPI routers and services in one deployable application.
- Consequences: Atomic database workflows and straightforward local development; provider calls can block request workers and scaling/deployment units are coupled. Split services only after measured needs and stable contracts.
