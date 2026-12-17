"""Test helpers shared by every service's test-suite."""
from __future__ import annotations

from .auth import issue_token


def bearer(role: str, sub: str | None = None, patient_id: str | None = None, staff_id: str | None = None) -> dict[str, str]:
    tok = issue_token(sub or f"u-{role}", role, patient_id=patient_id, staff_id=staff_id)
    return {"authorization": f"Bearer {tok}"}


def assert_event_contract(envelope: dict) -> None:
    """Contract test helper: validate a produced event against events/schemas/<type>.json."""
    import json
    import os
    from pathlib import Path

    import jsonschema

    root = Path(os.environ.get("SH_EVENTS_DIR", Path(__file__).resolve().parents[2] / "events" / "schemas"))
    schema = json.loads((root / f"{envelope['event_type']}.json").read_text())
    jsonschema.validate(envelope, schema)
