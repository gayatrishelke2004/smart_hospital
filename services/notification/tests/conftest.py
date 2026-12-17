import os

os.environ["SH_SKIP_MODULE_APP"] = "1"
os.environ.setdefault("SERVICE_NAME", "notification-service")

import pytest  # noqa: E402
from app.main import create_app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from shcommon.bus import InMemoryBus  # noqa: E402
from shcommon.testing import bearer  # noqa: E402,F401


@pytest.fixture
def bus():
    return InMemoryBus()


@pytest.fixture
def client(bus):
    app = create_app("sqlite://", bus, start_workers=False)
    with TestClient(app) as c:
        c.rt = app.state.runtime
        yield c


def published(bus, event_type):
    """Events of a type published by this service; each one is checked against its contract schema."""
    from shcommon.testing import assert_event_contract
    events = [e for _t, e in bus.published if e["event_type"] == event_type]
    for e in events:
        assert_event_contract(e)
    return events


def deliver(client, bus, topic, event_type, data, patient_id=None):
    """Simulate another service publishing an event to this service's subscription."""
    from shcommon.events import build_envelope
    client.rt.consumer.register_with(bus)
    bus.publish(topic, build_envelope(event_type, data, patient_id=patient_id))
    return client.rt.consumer.process_pending()
