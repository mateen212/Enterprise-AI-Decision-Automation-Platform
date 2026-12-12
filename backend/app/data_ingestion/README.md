# Data ingestion

## CSV request imports

The CSV import API is available to authenticated tenant administrators. Preview validates the file without persisting requests. Import stores each accepted row as a tenant-owned `BusinessRequest` in `submitted` state; it does not process, approve, or execute the request. Continue the request in the appropriate workflow screen.

`POST /api/v1/imports/preview` and `POST /api/v1/imports` accept `request_type` and a JSON object mapping source CSV headers to request payload fields. Common targets are `title`, `description`, `amount`, `currency`, and `requester_email`. Category fields may use a bare name or an explicit `category_details.<field>` target. The transformed payload is validated by the same `validate_request_payload` function used by interactive request intake.

| Request type | Required category fields | Optional category fields | Stable import identity |
|---|---|---|---|
| `purchase_request` | — | — | `external_request_id` |
| `customer_complaint` | `customer_reference`, `product_or_service` | `severity`, `customer_impact`, `evidence` (JSON array) | `external_ticket_id` |
| `financial_transaction` | `transaction_reference`, `counterparty` | — | `external_transaction_id` |
| `employee_request` | `request_kind`; leave also needs `start_date`/`end_date`; system access needs `requested_resource` | — | `external_request_id` |
| `vendor_invoice` | `vendor_id`, `invoice_number`, `invoice_date`, `amount`, `currency` | `purchase_order` | composite `vendor_id` + `invoice_number` |
| `operational_issue` | `affected_service`, `severity` | — | `external_incident_id` |

Example for a leave request:

```json
{
  "title": "title",
  "description": "description",
  "request_kind": "request_kind",
  "start_date": "leave_start",
  "end_date": "leave_end",
  "external_request_id": "request_id"
}
```

Dates are normalized to ISO format. Amounts must be finite, positive values within the request schema limit; currencies are normalized to uppercase three-letter codes. Complaint evidence must already be a JSON array of non-empty labels; the importer does not infer evidence. Severity, employee request kind, date order, required values, and the shared request payload size/shape checks are enforced before persistence.

Stable identity mappings are optional for compatibility with existing files. If a file maps any identity component, all components required for that request type must be mapped. Repeated identities inside a file are reported as duplicates. Database uniqueness also prevents importing an identity already stored for the same tenant and request type. Identical rows without a stable identity remain distinct because the importer cannot safely infer whether they represent the same business event. The identity is tenant-scoped; the same external identifier may exist in another tenant.

Import results distinguish inserted, duplicate/skipped, and rejected rows. Row-level validation and duplicate explanations are available from the import error report. A database failure rolls back the import's inserted rows and persists a failed job; retrying a completed job does not reinsert its rows. A retry of an identity-bearing file is also protected by the tenant-scoped uniqueness constraint.

## Security and limitations

- Tenant and submitter IDs come from the authenticated import request, never from CSV cells.
- Imports use the existing shared request table and do not create workflow-specific data outside validated `category_details`.
- CSV text is data only. Import does not call an LLM, evaluate a business policy, or execute an external action.
- PostgreSQL integration and browser acceptance status are recorded in `docs/release/BROWSER_BASED_FULL_PROJECT_ACCEPTANCE_REPORT.md`; SQLite-only tests are not PostgreSQL verification.
