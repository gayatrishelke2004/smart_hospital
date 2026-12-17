"""Test helpers shared by every service's test-suite."""
from __future__ import annotations

from .auth import issue_token


def bearer(role: str, sub: str | None = None, patient_id: str | None = None, staff_id: str | None = None) -> dict[str, str]:
    tok = issue_token(sub or f"u-{role}", role, patient_id=patient_id, staff_id=staff_id)
    return {"authorization": f"Bearer {tok}"}


def assert_event_contract(envelope: dict) -> None:
    """Contract test helper: validate a produced event against events/schemas/<type>.json."""
    import json

    import jsonschema

    root = _schemas_dir()
    schema = json.loads((root / f"{envelope['event_type']}.json").read_text())
    jsonschema.validate(envelope, schema)


def _schemas_dir():
    """events/schemas: SH_EVENTS_DIR, else search upwards from the working directory and from this file."""
    import os
    from pathlib import Path

    if os.environ.get("SH_EVENTS_DIR"):
        return Path(os.environ["SH_EVENTS_DIR"])
    for start in (Path.cwd(), Path(__file__).resolve()):
        for d in (start, *start.parents):
            if (d / "events" / "schemas").is_dir():
                return d / "events" / "schemas"
    raise FileNotFoundError("events/schemas not found; set SH_EVENTS_DIR")
