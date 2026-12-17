"""Repository-level contract checks: every schema has a topic, minimal events validate,
forbidden personal / clinical-text fields are rejected."""
import json
from pathlib import Path

import jsonschema
import pytest
from shcommon.events import EVENT_TOPICS, build_envelope

SCHEMAS = Path(__file__).resolve().parents[2] / "events" / "schemas"
SAMPLE = {"string": "x", "integer": 1, "number": 1.5, "boolean": True, "array": ["a"], "object": {}}


@pytest.mark.parametrize("path", sorted(SCHEMAS.glob("*.json")), ids=lambda p: p.stem)
def test_schema_has_topic_and_minimal_event_validates(path):
    schema = json.loads(path.read_text())
    et = path.stem
    assert et in EVENT_TOPICS, f"{et} has no topic"
    data_schema = schema["properties"]["data"]
    data = {k: SAMPLE[v["type"]] for k, v in data_schema["properties"].items()}
    env = build_envelope(et, data, patient_id="P-000001")
    jsonschema.validate(env, schema)
    with pytest.raises(jsonschema.ValidationError):  # names / free text are never allowed in events
        jsonschema.validate({**env, "data": {**data, "first_name": "Asha"}}, schema)
