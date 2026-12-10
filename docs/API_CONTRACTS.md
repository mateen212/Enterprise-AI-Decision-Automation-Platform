# API contracts: Modules 4-6

All routes below are under `/api/v1` and require a bearer access token. Tenant
ownership is derived from the authenticated user; endpoints do not accept a
tenant ID. Cross-tenant IDs return `404`.

## Knowledge

| Method and path | Access | Contract |
|---|---|---|
| `POST /knowledge/documents` | tenant admin | Multipart `title`, `version`, `file`; supports UTF-8 `.txt` and text-based `.pdf`; returns document metadata |
| `GET /knowledge/documents` | authenticated tenant user | Lists the caller tenant's document metadata |
| `GET /knowledge/documents/{document_id}` | authenticated tenant user | Gets metadata only; never returns a storage path |
| `DELETE /knowledge/documents/{document_id}` | tenant admin | Deletes tenant-scoped chunks and metadata, then the local file |
| `POST /knowledge/search` | authenticated tenant user | JSON `{ "query": "...", "limit": 5 }`; `limit` is 1-10; returns tenant-scoped passages and similarity |

Upload defaults to 10 MiB (`KNOWLEDGE_MAX_UPLOAD_BYTES`). Oversized uploads return
`413`; unsupported, invalid, encrypted, or text-empty documents return `422`.
Embedding or vector-search unavailability returns `503`. Semantic search
requires PostgreSQL with pgvector; SQLite is not a search backend.

## Purchase request intake

| Method and path | Access | Contract |
|---|---|---|
| `POST /requests` | authenticated tenant user | JSON `{ "request_type":"purchase", "payload":{"title":"Laptop","description":"Replacement","amount":1200,"currency":"USD"} }`; creates a submitted `purchase_request` and a request event |

This vertical-slice intake currently accepts only purchase requests. The alias
`purchase` is canonicalized to the existing `purchase_request` domain value.
The authenticated user's tenant and user IDs are assigned server-side; caller
supplied tenant IDs are rejected. Title, description, amount, optional
three-letter currency, and serialized payload size are validated.

## Machine learning

| Method and path | Access | Contract |
|---|---|---|
| `POST /ml/purchase-risk/models/train` | tenant admin | JSON `{"examples":[{"features":{"amount":1200,"category":"computer"},"label":"elevated"}, ...]}`; requires 8-10,000 examples and both labels |
| `POST /ml/purchase-risk/models/{model_id}/activate` | tenant admin | Activates a candidate if holdout accuracy is at least 0.60 |
| `GET /ml/purchase-risk/models` | authenticated tenant user | Lists only the caller tenant's model metadata and evaluation metrics |
| `POST /ml/purchase-risk/requests/{request_id}/predict` | authenticated tenant user | Predicts a stored `purchase_request`; persists prediction and model version |

Training supports only `amount`, `budget_remaining`, `category`, `currency`,
`department`, and `vendor`. It is an explicit administrative operation; normal
request submission/inference does not train a model. Missing deployment returns
`503`; unsupported request types/features return `422`. A prediction response
includes `decision_authority: "advisory_only"`.

## LLM analysis

| Method and path | Access | Contract |
|---|---|---|
| `POST /analysis/purchase/{request_id}` | authenticated tenant user | Uses the stored purchase request, active ML signal, and up to five tenant knowledge passages; persists validated structured analysis |
| `GET /analysis/{analysis_id}` | authenticated tenant user | Retrieves an analysis only when it belongs to the caller tenant |

Analysis output includes summary, risk level, policy alignment, a human-review
flag, and exact-quote citations resolved to tenant-owned document/chunk
metadata. High risk or policy conflict cannot be returned without the
human-review flag. It is not a final decision and does not trigger an action.
Missing model/policy/provider returns `503`; nonexistent or cross-tenant
requests return `404`; invalid request category returns `422`.

The only implemented provider is local Ollama via `OLLAMA_BASE_URL` and
`OLLAMA_MODEL`; no provider credential is required. The endpoint must be
loopback/private or Docker Desktop's `host.docker.internal`. Calls have a
configurable timeout (`OLLAMA_TIMEOUT_SECONDS`, default 30 seconds). The current
development machine has no Ollama listener, so live provider completion must be
verified after Ollama is started and the model is available.
