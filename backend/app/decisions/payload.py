import hashlib
import json
import math
from decimal import Decimal
from typing import Any


def _canonical_json(value: Any) -> str:
    """Serialize JSON data deterministically, normalizing equivalent numbers."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Purchase payload numbers must be finite")
        value = Decimal(str(value))
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Purchase payload numbers must be finite")
        if value == 0:
            return "0"
        normalized = value.normalize()
        return format(normalized, "f")
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=True, separators=(",", ":"))
    if isinstance(value, list):
        return "[" + ",".join(_canonical_json(item) for item in value) + "]"
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise ValueError("Purchase payload object keys must be strings")
        return "{" + ",".join(
            json.dumps(key, ensure_ascii=True) + ":" + _canonical_json(value[key])
            for key in sorted(value)
        ) + "}"
    raise ValueError("Purchase payload must contain only JSON-compatible values")


def canonical_decision_payload(payload: dict[str, Any]) -> str:
    if not isinstance(payload, dict):
        raise ValueError("Purchase payload must be a JSON object")
    canonical = _canonical_json(payload)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
