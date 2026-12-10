import hashlib
import json
from typing import Any


DECISION_RELEVANT_FIELDS = frozenset(
    {
        "amount",
        "currency",
        "vendor",
        "items",
        "quantities",
        "department",
        "budget",
        "title",
        "description",
        "category",
    }
)


def canonical_decision_payload(payload: dict[str, Any]) -> str:
    if not isinstance(payload, dict):
        raise ValueError("Purchase payload must be a JSON object")
    relevant = {
        key: payload[key]
        for key in DECISION_RELEVANT_FIELDS
        if key in payload
    }
    canonical = json.dumps(
        relevant,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
