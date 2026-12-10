# Policy and Document Management

## Policies

Tenant administrators create structured purchase policies through `PUT /api/v1/policies/purchase`, list tenant policy history, activate versions, and deactivate the active version. The deterministic policy validator owns rule shape and execution. Natural-language documents may provide retrieval evidence but never become executable policy automatically; LLM analysis remains advisory.

The tenant dashboard supports creation of inactive structured policy drafts and activation/deactivation. It displays policy version and active status. Validation errors are returned by the deterministic backend service. Current API supports the purchase policy category only. There is no complete audit history view, edit-in-place draft workflow, or generic category/role configurator yet.

## Knowledge documents

Tenant administrators upload UTF-8 TXT or text-extractable PDF using the existing ingestion service, which parses, chunks, embeds, persists metadata, and indexes tenant-scoped chunks. The dashboard lists status/version and allows authorized deletion. Retrieval requires indexed status and filters by authenticated tenant. Storage identifiers are opaque UUID-derived values outside the public static directory.

The ingestion endpoint enforces a configured byte cap and parser restrictions. It currently has no malware scanner, reprocess endpoint, version history UI, retirement state, or durable object-storage backend. PDF/LLM prompt injection remains a content risk; documents are untrusted evidence, not system instructions.

## Integrations

The tenant administrator dashboard can create the existing PostgreSQL source configuration and trigger its connection test and preview APIs. Raw credentials are not accepted or returned; the server resolves approved secret references and validates host/DNS/TLS/read-only behavior. A form does not mean a live integration. Production use requires testing against a controlled real source with a read-only account and host allowlist. Enable/disable controls, import history/error review, and retry UI remain incomplete.
