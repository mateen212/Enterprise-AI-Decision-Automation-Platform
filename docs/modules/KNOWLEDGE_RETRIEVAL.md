# Module 4: policy and knowledge retrieval

## Implemented

- Tenant-admin document upload and deletion; tenant-scoped metadata listing and lookup.
- UTF-8 TXT and text-based PDF extraction, a 10 MiB default upload limit, deterministic
  1,000-character chunks with 150-character overlap, SHA-256 chunk hashes.
- Local CPU embeddings using `sentence-transformers/all-MiniLM-L6-v2` (384 dimensions).
- pgvector HNSW cosine retrieval filtered by the authenticated tenant and indexed status.
- Opaque tenant/document UUID filesystem storage with restrictive file permissions.

## Not included

OCR/scanned PDF, DOCX, source page coordinates, background ingestion, cloud/object storage,
automated retention, or orphan cleanup. Existing image-only PDF content can produce an empty
text error. An embedding model is downloaded on first use if absent from the local cache.

## Migration and API

Migration `4f2c9a7d1b60` adds document/chunk fields and a partial HNSW index. It does not remove
the pgvector extension on downgrade. The upload, list, get, delete, and search routes are
documented in [API contracts](../API_CONTRACTS.md).
