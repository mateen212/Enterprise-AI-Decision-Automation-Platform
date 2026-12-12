# Vendor invoice workflow

## Implemented scope

Invoice intake validates vendor ID, invoice number/date, positive amount and currency. The shared request table stores the request; a tenant-scoped canonical vendor/invoice identity prevents a duplicate from being inserted twice. The workflow does not perform OCR, attachment extraction, purchase-order lookup, accounting reconciliation or payment.

## Tenant policy

Policy type: `vendor_invoice`. Example:

```json
{
  "required_reviewer_roles": ["approver"],
  "maximum_amount": 50000,
  "purchase_order_required": true
}
```

An amount above the configured maximum is rejected. A missing required purchase-order reference produces `request_information`, which cannot be approved. An authorized reviewer can request the information; only the invoice owner may provide the PO reference through the information endpoint. That returns the request to `submitted`, supersedes the prior decision, and requires fresh evaluation. If policy permits and required references are present, independent review remains mandatory. PO presence is not proof that the PO exists or matches.

## Lifecycle and APIs

1. `POST /api/v1/requests` validates and persists the invoice; duplicate vendor/invoice identity returns HTTP 409.
2. An `admin` or `decision_evaluator` processes with `POST /api/v1/domain-workflows/vendor_invoice/{request_id}/process`.
3. The service evaluates the tenant's active policy and persists a decision, event and audit event.
4. A non-owner with a policy-required role reviews using `POST .../{request_id}/review`, with `approve`, `reject`, or `request_information` plus a comment.
5. If information was requested, the owner uses `PATCH /api/v1/domain-workflows/vendor_invoice/{request_id}/information` with `purchase_order`; the request returns to submitted and must be reprocessed.
6. After a fresh approval, an independent admin/approver calls `POST .../{request_id}/execute-mock`. This records a mock accounting disposition only.

Tenant administrators manage immutable versions through `/api/v1/policies/domain/vendor_invoice` (GET/PUT) and activate a version with `POST /api/v1/policies/domain/vendor_invoice/{policy_id}/activate`.

## Limits

No OCR, attachment-to-invoice association, PO database, vendor master, duplicate similarity matching, tax validation, accounting provider, payment or real ledger write is implemented. CSV import does not currently construct structured invoice `category_details`; imported rows fail safely at processing and should be submitted through the structured request API/UI. The dashboard reports only the deterministic fields available to the service and labels completion as a mock action.
