import json
import logging

import pytest
from shcommon.auth import decode_token, issue_token
from shcommon.bus import InMemoryBus
from shcommon.consumer import EventConsumer
from shcommon.db import Database
from shcommon.errors import AuthInvalidError, DependencyUnavailableError
from shcommon.logging import JsonFormatter
from shcommon.outbox import OutboxRelay, publish_event
from shcommon.privacy import patient_ref, scrub
from shcommon.resilience import CircuitBreaker, CircuitOpenError
from sqlalchemy import Column, Integer, String, func, select
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Thing(Base):
    __tablename__ = "thing"
    id = Column(Integer, primary_key=True)
    label = Column(String(20))


@pytest.fixture
def db():
    d = Database("sqlite://", Base)
    d.create_all()
    return d


def test_patient_ref_is_stable_and_pseudonymous():
    a, b = patient_ref("P-1"), patient_ref("P-1")
    assert a == b and a.startswith("p_") and "P-1" not in a
    assert patient_ref("P-2") != a


def test_scrub_removes_personal_fields_and_masks_contacts():
    out = scrub({"patient_name": "Asha", "phone": "9876543210", "operation": "call a@b.com or +91 98765 43210",
                 "status": 200, "clinical_notes": "x"})
    assert "patient_name" not in out and "phone" not in out and "clinical_notes" not in out
    assert "[email]" in out["operation"] and "[phone]" in out["operation"]


def test_json_formatter_never_emits_names():
    rec = logging.LogRecord("smarthospital.x", logging.INFO, __file__, 1, "booked for a@b.com", None, None)
    rec.patient_name = "Asha Rao"
    rec.event = "appointment.booked"
    doc = json.loads(JsonFormatter().format(rec))
    assert "Asha" not in json.dumps(doc) and doc["event"] == "appointment.booked" and "[email]" in doc["message"]


def test_token_round_trip_and_tamper():
    tok = issue_token("u1", "doctor", staff_id="D-1")
    u = decode_token(tok)
    assert u.role == "doctor" and u.staff_id == "D-1"
    with pytest.raises(AuthInvalidError):
        decode_token(tok[:-2] + ("aa" if not tok.endswith("aa") else "bb"))


def test_circuit_breaker_opens_and_half_opens():
    cb = CircuitBreaker("x", failure_threshold=2, reset_s=0.0)
    cb.on_failure(); cb.on_failure()
    assert cb.state == "open"
    cb.before_call()  # reset_s=0 -> half-open
    assert cb.state == "half_open"
    cb.on_success()
    assert cb.state == "closed"
    cb2 = CircuitBreaker("y", failure_threshold=1, reset_s=60)
    cb2.on_failure()
    with pytest.raises(CircuitOpenError):
        cb2.before_call()
    assert issubclass(CircuitOpenError, DependencyUnavailableError)


def test_outbox_relay_consumer_idempotency_and_dead_letter(db):
    bus = InMemoryBus(max_delivery_count=3)
    consumer = EventConsumer(db, bus, "test-consumer")
    seen = []

    @consumer.on("AppointmentBooked", "appointment-events")
    def _h(s, env):
        s.add(Thing(label=env.data["appointment_id"]))
        seen.append(env.event_id)

    consumer.register_with(bus)
    with db.session() as s:
        s.add(Thing(label="business"))
        env = publish_event(s, db, "AppointmentBooked", {"appointment_id": "A-1"}, patient_id="P-1")
    relay = OutboxRelay(db, bus, "producer")
    assert relay.backlog() == 1
    assert relay.relay_once() == 1 and relay.backlog() == 0
    # duplicate delivery (at-least-once) must not double-apply
    bus.publish("appointment-events", env)
    consumer.process_pending()
    assert seen == [env["event_id"]]
    # malformed event -> dead-letter + failed_work row
    bus.publish_raw("appointment-events", "{not json")
    consumer.process_pending()
    assert len(bus.dead[("appointment-events", "test-consumer")]) == 1
    with db.session() as s:
        assert s.execute(select(func.count()).select_from(db.infra.failed_work)).scalar_one() == 1
        assert s.execute(select(func.count()).select_from(Thing)).scalar_one() == 2


def test_transient_failure_retried_then_dead_lettered(db):
    bus = InMemoryBus(max_delivery_count=2)
    consumer = EventConsumer(db, bus, "c2")
    calls = {"n": 0}

    @consumer.on("LabOrdered", "emr-events")
    def _h(s, env):
        calls["n"] += 1
        raise RuntimeError("transient")

    consumer.register_with(bus)
    with db.session() as s:
        publish_event(s, db, "LabOrdered", {"order_id": "L-1", "tests": ["CBC"]})
    OutboxRelay(db, bus, "p").relay_once()
    consumer.process_pending()
    assert calls["n"] == 2 and len(bus.dead[("emr-events", "c2")]) == 1
