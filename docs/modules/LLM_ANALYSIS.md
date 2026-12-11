# Module 6: provider-adapted LLM analysis

## Implemented

- A provider protocol and local Ollama adapter using Ollama's `/api/chat` endpoint.
- Strict structured result validation for summary, risk level, policy alignment, human-review
  requirement, and citations; no hidden chain-of-thought is requested.
- Purchase analysis combines the tenant's stored request, an active tenant ML prediction, and up
  to five tenant-scoped vector search results.
- Every returned citation must reference a retrieved chunk and contain an exact source quote.
- Analyses are stored with tenant/request IDs, provider/model, prompt version, and result.
- Authenticated clients can check `/api/v1/analysis/status`; it reports sanitized local Ollama
  availability and configured-model presence without exposing the endpoint URL.
- Provider calls have a timeout, do not use environment proxies, and are limited to local/private
  configured endpoints. The only configured provider is Ollama.

## Purchase request vertical slice

Create a tenant-owned request through `POST /api/v1/requests` before invoking
`POST /api/v1/analysis/purchase/{request_id}`. Intake currently accepts only
purchase requests; `purchase` maps to the canonical `purchase_request` type.
Tenant and submitting-user IDs come from authentication, not the request body.

## Boundary and setup

Analysis is evidence/recommendation only. It does not decide, approve, reject, or execute a
purchase. The deterministic decision/approval engine and Module 7 orchestration are outside this
scope. Install/start Ollama on the host, run `ollama pull qwen2.5:3b`, and ensure the API container
can reach `OLLAMA_BASE_URL` before using the analysis route. The current environment has no
Ollama listener, so provider-specific live completion remains unverified. Provider response,
schema, citation, failure, and endpoint restrictions have automated tests.

Migration `1c6a9f3d8e52` creates the tenant-scoped analysis table. See
[API contracts](../API_CONTRACTS.md).
