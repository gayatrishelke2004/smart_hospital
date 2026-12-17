"""Privacy helpers: pseudonymous patient references and scrubbing of telemetry.

Rule (section 7.12): never record names, phone numbers, addresses, insurance ids,
free-text notes, lab values or full prompts in logs, traces or metric dimensions.
"""
from __future__ import annotations

import hashlib
import hmac
import re
from typing import Any

from .config import get_settings

# Keys that must never reach telemetry. Matching is case-insensitive and on substrings.
DENY_KEYS = (
    "name", "phone", "email", "address", "dob", "date_of_birth", "insurance", "note",
    "complaint", "diagnosis", "value", "prompt", "response", "password", "token", "contact",
    "symptom", "text", "message_body", "allerg",
)
# Keys that look like deny keys but are safe identifiers / metadata.
ALLOW_KEYS = {
    "service", "event", "event_type", "event_id", "operation", "status", "error_code",
    "patient_ref", "user_role", "duration_ms", "trace_id", "span_id", "correlation_id",
    "audit", "agent", "rule", "tool", "deployment", "department", "channel", "level", "ts",
    "logger", "consumer", "topic", "delivery_count", "resource_type", "resource_id", "action",
    "purpose", "outcome", "intent", "test_group", "ward", "kind", "reason", "code", "message",
    "exception", "count", "attempt", "approval_id", "workflow", "role", "path", "method",
    "name_of_metric",
}

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
# international (+country code) or Indian mobile numbers; does not touch ids, timestamps or trace ids
_PHONE = re.compile(r"(?<![\w-])(?:\+\d[\d\s-]{8,14}\d|[6-9]\d{9})(?![\w-])")


def patient_ref(patient_id: str | None) -> str | None:
    """Keyed hash so support staff can follow a case without seeing identity."""
    if not patient_id:
        return None
    key = get_settings().patient_ref_hmac_key.encode()
    return "p_" + hmac.new(key, str(patient_id).encode(), hashlib.sha256).hexdigest()[:12]


def mask_text(text: str) -> str:
    text = _EMAIL.sub("[email]", text)
    return _PHONE.sub("[phone]", text)


def is_denied_key(key: str) -> bool:
    k = key.lower()
    if k in ALLOW_KEYS:
        return False
    return any(d in k for d in DENY_KEYS)


def scrub(fields: dict[str, Any]) -> dict[str, Any]:
    """Remove denied keys and mask contact details in remaining string values."""
    clean: dict[str, Any] = {}
    for k, v in fields.items():
        if is_denied_key(k):
            continue
        if isinstance(v, str):
            v = mask_text(v)
        clean[k] = v
    return clean
