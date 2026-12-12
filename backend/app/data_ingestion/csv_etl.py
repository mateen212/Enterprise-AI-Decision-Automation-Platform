import csv
import hashlib
import io
import json
import re
from decimal import Decimal, InvalidOperation
from datetime import date, datetime

from email_validator import EmailNotValidError, validate_email
from backend.app.requests.validation import validate_request_payload


REQUIRED_FIELDS = {
    "title",
    "description",
}

CANONICAL_REQUEST_TYPES = {
    "purchase": "purchase_request",
    "purchase_request": "purchase_request",
    "customer_complaint": "customer_complaint",
    "customer complaint": "customer_complaint",
    "financial_transaction": "financial_transaction",
    "financial transaction": "financial_transaction",
    "employee_request": "employee_request",
    "employee request": "employee_request",
    "vendor_invoice": "vendor_invoice",
    "vendor invoice": "vendor_invoice",
    "operational_issue": "operational_issue",
    "operational issue": "operational_issue",
}

REQUEST_IDENTITY_FIELDS = {
    "purchase_request": ("external_request_id",),
    "customer_complaint": ("external_ticket_id",),
    "financial_transaction": ("external_transaction_id",),
    "employee_request": ("external_request_id",),
    "vendor_invoice": ("vendor_id", "invoice_number"),
    "operational_issue": ("external_incident_id",),
}

CATEGORY_DETAIL_FIELDS = {
    "customer_complaint": {
        "customer_reference", "product_or_service", "severity",
        "customer_impact", "evidence",
    },
    "financial_transaction": {"transaction_reference", "counterparty"},
    "employee_request": {
        "request_kind", "start_date", "end_date", "requested_resource",
    },
    "vendor_invoice": {
        "vendor_id", "invoice_number", "invoice_date", "purchase_order",
    },
    "operational_issue": {"affected_service", "severity"},
}

DATE_FIELDS = {"date", "requested_at", "due_date", "start_date", "end_date", "invoice_date"}
AMOUNT_FIELDS = {"amount", "total", "quantity", "invoice_amount"}
EMAIL_FIELDS = {"email", "requester_email", "customer_email"}


def _mapping_target(request_type, target):
    target = target.strip()
    if target.startswith("category_details."):
        field = target.removeprefix("category_details.")
        if field not in CATEGORY_DETAIL_FIELDS.get(request_type, set()):
            raise ValueError(f"Unsupported category field mapping: {target}")
        return "category_details", field
    if target in CATEGORY_DETAIL_FIELDS.get(request_type, set()):
        return "category_details", target
    return "payload", target


def canonical_request_type(value):
    text = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    canonical = CANONICAL_REQUEST_TYPES.get(text)
    if canonical is None:
        raise ValueError(
            "request_type must be one of: purchase_request, "
            "customer_complaint, financial_transaction, employee_request, "
            "vendor_invoice, operational_issue"
        )
    return canonical


def validate_mapping(headers, mapping, request_type):
    if not isinstance(mapping, dict):
        raise ValueError("mapping must be a JSON object")
    if any(
        not isinstance(source, str)
        or not source.strip()
        or not isinstance(target, str)
        or not target.strip()
        for source, target in mapping.items()
    ):
        raise ValueError("mapping source and target names must be non-empty strings")

    missing_sources = sorted(set(mapping) - set(headers))
    if missing_sources:
        raise ValueError(
            "Mapping refers to missing source columns: "
            + ", ".join(missing_sources)
        )

    category = canonical_request_type(request_type)
    identity_fields = set(REQUEST_IDENTITY_FIELDS[category])
    configured_identity_fields = {
        field
        for target in mapping.values()
        for _destination, field in [_mapping_target(category, target)]
        if field in identity_fields
    }
    if configured_identity_fields and configured_identity_fields != identity_fields:
        required = ", ".join(REQUEST_IDENTITY_FIELDS[category])
        raise ValueError(
            f"Identity mapping for {category} must map all required fields: {required}"
        )
    normalized_targets = [_mapping_target(category, target) for target in mapping.values()]
    if len(normalized_targets) != len(set(normalized_targets)):
        raise ValueError("Each request field may be mapped from only one CSV column")
    return category, configured_identity_fields


def count_rejected_rows(errors):
    return len({
        error["row_number"] for error in errors
        if error.get("error_code") != "DUPLICATE_RECORD"
    })


def count_duplicate_rows(errors):
    return len({
        error["row_number"] for error in errors
        if error.get("error_code") == "DUPLICATE_RECORD"
    })


def detect_duplicate_headers(headers):
    normalized = [header.strip() for header in headers]
    duplicates = sorted({
        header for header in normalized
        if header and normalized.count(header) > 1
    })
    return duplicates


def extract_csv(
    content: bytes,
    max_rows: int,
):
    if not content:
        raise ValueError("CSV file is empty")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError("CSV must be UTF-8 encoded") from error

    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel

    reader = csv.DictReader(io.StringIO(text, newline=""), dialect=dialect)
    if reader.fieldnames is None:
        raise ValueError("CSV has no header row")

    headers = [header.strip() if header else "" for header in reader.fieldnames]
    if any(not header for header in headers):
        raise ValueError("CSV contains missing or empty headers")
    duplicates = detect_duplicate_headers(headers)
    if duplicates:
        raise ValueError(
            "CSV contains duplicate headers: " + ", ".join(duplicates)
        )

    rows = []
    try:
        for row_number, row in enumerate(reader, start=2):
            if None in row:
                raise ValueError(
                    f"Malformed CSV row {row_number}: too many columns"
                )
            if row_number - 1 > max_rows:
                raise ValueError(
                    f"CSV exceeds the maximum row count of {max_rows}"
                )
            rows.append({
                "row_number": row_number,
                "values": {
                    key.strip(): (value.strip() if isinstance(value, str) else value)
                    for key, value in row.items()
                },
            })
    except csv.Error as error:
        raise ValueError(f"Malformed CSV: {error}") from error

    if not rows:
        raise ValueError("CSV has a header but no data rows")
    return headers, rows


def normalize_date(value):
    if not value:
        raise ValueError("required date is missing")
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError("date must use YYYY-MM-DD or a supported numeric date format")


def normalize_amount(value):
    text = str(value).strip().replace(",", "").replace("$", "").replace("€", "")
    try:
        amount = Decimal(text)
    except (InvalidOperation, ValueError) as error:
        raise ValueError("amount must be a valid number") from error
    if not amount.is_finite():
        raise ValueError("amount must be a finite number")
    return str(amount)


def normalize_currency(value):
    currency = str(value).strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("currency must be a three-letter ISO-style code")
    return currency


def normalize_email(value):
    email = str(value).strip().lower()
    try:
        return validate_email(email, check_deliverability=False).normalized
    except EmailNotValidError as error:
        raise ValueError("email address is invalid") from error


def transform_and_validate(headers, rows, mapping, request_type):
    request_type, identity_fields = validate_mapping(headers, mapping, request_type)
    valid = []
    errors = []
    seen_identity_keys = set()

    for row in rows:
        row_number = row["row_number"]
        source = row["values"]
        payload = {}
        category_details = {}
        row_errors = []

        for source_field, target_field in mapping.items():
            value = source.get(source_field)
            if value is None or str(value).strip() == "":
                continue

            target = target_field.strip()
            try:
                destination, field = _mapping_target(request_type, target)
                if field in DATE_FIELDS:
                    normalized = normalize_date(value)
                elif field in AMOUNT_FIELDS:
                    normalized = float(normalize_amount(value))
                elif field == "currency":
                    normalized = normalize_currency(value)
                elif field in EMAIL_FIELDS:
                    normalized = normalize_email(value)
                elif field == "customer_impact":
                    try:
                        normalized = float(Decimal(str(value).strip()))
                    except (InvalidOperation, ValueError) as error:
                        raise ValueError("customer_impact must be a number from 0 to 5") from error
                elif field == "evidence":
                    try:
                        normalized = json.loads(str(value))
                    except json.JSONDecodeError as error:
                        raise ValueError("evidence must be a JSON array of labels") from error
                else:
                    normalized = str(value).strip()
                if destination == "category_details":
                    category_details[field] = normalized
                    # Keep stable legacy identity fields at the top level for
                    # compatibility with migration backfills and API intake.
                    if field in REQUEST_IDENTITY_FIELDS[request_type]:
                        payload[field] = normalized
                else:
                    payload[field] = normalized
            except ValueError as error:
                row_errors.append({
                    "row_number": row_number,
                    "field_name": target,
                    "error_code": "INVALID_VALUE",
                    "explanation": str(error),
                    "source_value": str(value),
                })

        if category_details:
            payload["category_details"] = category_details

        for required in REQUIRED_FIELDS:
            if not payload.get(required):
                row_errors.append({
                    "row_number": row_number,
                    "field_name": required,
                    "error_code": "REQUIRED_FIELD",
                    "explanation": f"{required} is required",
                    "source_value": None,
                })

        for identity_field in identity_fields:
            if not payload.get(identity_field):
                row_errors.append({
                    "row_number": row_number,
                    "field_name": identity_field,
                    "error_code": "MISSING_IDENTITY_KEY",
                    "explanation": (
                        f"Configured identity field {identity_field} is required"
                    ),
                    "source_value": source.get(
                        next(
                            source_field
                            for source_field, target_field in mapping.items()
                            if _mapping_target(request_type, target_field)[1] == identity_field
                        )
                    ),
                })

        if not row_errors:
            try:
                validate_request_payload(request_type, payload)
            except ValueError as error:
                row_errors.append({
                    "row_number": row_number,
                    "field_name": "category_details" if "category_details" in str(error) or any(
                        field in str(error) for field in CATEGORY_DETAIL_FIELDS.get(request_type, set())
                    ) else "payload",
                    "error_code": "INVALID_REQUEST",
                    "explanation": str(error),
                    "source_value": None,
                })

        if row_errors:
            errors.extend(row_errors)
        else:
            identity_key = None
            if identity_fields:
                identity = {
                    field: payload[field]
                    for field in REQUEST_IDENTITY_FIELDS[request_type]
                }
                canonical = json.dumps(
                    {"request_type": request_type, "identity": identity},
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=True,
                )
                identity_key = hashlib.sha256(
                    canonical.encode("utf-8")
                ).hexdigest()
                if identity_key in seen_identity_keys:
                    errors.append({
                        "row_number": row_number,
                        "field_name": "identity",
                        "error_code": "DUPLICATE_RECORD",
                        "explanation": "This business identity already appears earlier in the import",
                        "source_value": None,
                    })
                    continue
                seen_identity_keys.add(identity_key)
            valid.append({
                "row_number": row_number,
                "payload": payload,
                "identity_key": identity_key,
            })

    return valid, errors
