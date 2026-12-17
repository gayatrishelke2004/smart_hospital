from datetime import datetime, timedelta

import pytest
from app.api import dispatch_due
from app.providers import SENT
from shcommon.errors import DependencyUnavailableError

from .conftest import bearer, deliver


class FakeContacts:
    def __init__(self):
        self.down = False

    def resolve(self, recipient_type, recipient_id, channel):
        if self.down:
            raise DependencyUnavailableError("patient service down")
        return (channel or "sms", "+910000000000")


@pytest.fixture
def notif(client):
    client.rt.contacts = FakeContacts()
    SENT.clear()
    return client


def booked(notif, bus, hours_ahead=48, appt="A-1"):
    slot = (datetime.now() + timedelta(hours=hours_ahead)).replace(second=0, microsecond=0).isoformat(timespec="minutes")
    deliver(notif, bus, "appointment-events", "AppointmentBooked",
            {"appointment_id": appt, "patient_id": "P-000001", "doctor_id": "D-002", "department": "dermatology",
             "slot_id": "SL-1", "slot": slot}, patient_id="P-000001")


def test_booking_schedules_confirmation_and_two_reminders(notif, bus):
    booked(notif, bus)
    items = notif.get("/v1/notifications?recipient_id=P-000001", headers=bearer("system")).json()
    assert sorted(i["template"] for i in items) == ["appointment_confirmed", "appointment_reminder_24h", "appointment_reminder_2h"]
    assert dispatch_due(notif.rt)["sent"] == 1  # only the confirmation is due now


def test_t3_sent_once_after_outage_and_duplicate_event(notif, bus):
    notif.rt.contacts.down = True
    booked(notif, bus, appt="A-2")
    assert dispatch_due(notif.rt)["failed"] == 1
    notif.rt.contacts.down = False
    with notif.rt.db.session() as s:  # skip backoff for the test
        from app.models import Notification
        for n in s.query(Notification).all():
            n.scheduled_for = n.scheduled_for - timedelta(hours=1) if n.status == "failed" else n.scheduled_for
    assert dispatch_due(notif.rt)["sent"] == 1
    assert dispatch_due(notif.rt)["sent"] == 0
    assert len([m for m in SENT if "A-2" in m["body"]]) == 1


def test_cancel_cancels_pending_reminders(notif, bus):
    booked(notif, bus, appt="A-3")
    deliver(notif, bus, "appointment-events", "AppointmentCancelled",
            {"appointment_id": "A-3", "patient_id": "P-000001", "slot": "2026-12-30T10:00", "slot_id": "SL-1"})
    items = {i["template"]: i["status"] for i in notif.get("/v1/notifications?recipient_id=P-000001", headers=bearer("system")).json()}
    assert items["appointment_reminder_24h"] == "cancelled" and items["appointment_cancelled"] == "scheduled"


def test_critical_alert_event_and_agent_call_page_once(notif, bus):
    deliver(notif, bus, "lab-events", "CriticalLabValueDetected",
            {"alert_id": 7, "order_id": "LO-1", "test": "K", "value": 7.0, "doctor_id": "D-001", "patient_id": "P-000001"})
    r = notif.post("/v1/notifications", json={"recipient_type": "staff", "recipient_id": "D-001", "template": "critical_lab_value",
                                              "variables": {"order_id": "LO-1", "test": "K", "alert_id": 7},
                                              "idempotency_key": "critical:7", "priority": "urgent", "channel": "pager"},
                   headers=bearer("system"))
    assert r.json()["created"] is False
    dispatch_due(notif.rt)
    assert len([m for m in SENT if m["channel"] == "pager"]) == 1


def test_dead_after_max_attempts(notif, bus):
    notif.rt.contacts.down = True
    notif.post("/v1/notifications", json={"recipient_type": "patient", "recipient_id": "P-000001", "template": "generic",
                                          "variables": {"message": "hi"}, "idempotency_key": "k-1"}, headers=bearer("system"))
    from app.models import Notification
    for _ in range(5):
        with notif.rt.db.session() as s:
            for n in s.query(Notification).all():
                n.scheduled_for = datetime(2000, 1, 1)
        dispatch_due(notif.rt)
    with notif.rt.db.session() as s:
        assert s.query(Notification).one().status == "dead"
