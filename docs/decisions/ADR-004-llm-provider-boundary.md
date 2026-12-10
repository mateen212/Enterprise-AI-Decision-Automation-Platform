# ADR-004: Keep LLM access behind an adapter

- Status: Accepted
- Date: 2026-12-10
- Context: Analysis needs structured language output, while deployments may choose different models/providers.
- Options: Provider-specific calls in business logic; adapter interface; no LLM.
- Decision: Keep provider interaction behind an analysis adapter; the current integrated provider is local Ollama.
- Consequences: Business code can validate a stable response contract, but provider portability is not yet proven and local model availability must be monitored. No external provider is implemented.
