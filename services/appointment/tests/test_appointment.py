import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import pytest
from app.main import create_app
from fastapi.testclient import TestClient
from shcommon.bus import InMemoryBus
from shcommon.errors import DependencyUnavailableError

from .conftest import bearer, published

TOMORROW = date.today() + timedelta(days=1)


class FakeDirectory:
    def __init__(self):
        self.down = False
        self.slots = {}
        for h in (9, 10, 11, 15):
            start = datetime.combine(TOMORROW, datetime.min.time()).replace(hour=h)
            sid = f"SL-D-002-{start:%Y%m%d%H%M}"
            self.slots[sid] = {"slot_id": sid, "doctor_id": "D-002", "department": "dermatology",
                               "start": start.isoformat(), "end": (start + timedelta(minutes=15)).isoformat(),
                               "status": "available"}

    def search(self, department, day, doctor_id):
        if self.down:
            raise DependencyUnavailableError("doctor-staff down")
        return list(self.slots.values())

    def get_slot(self, slot_id):
        if self.down:
            raise DependencyUnavailableError("doctor-staff down")
        return self.slots[slot_id]


@pytest.fixture
def appt(client):
    client.rt.doctors = FakeDirectory()
    return client


P1 = bearer("patient", patient_id="P-000001")


def first_slot(c):
    return sorted(c.rt.doctors.slots)[0]


def test_search_book_and_event(appt, bus):
    free = appt.get(f"/v1/appointments/slots?date={TOMORROW}&department=dermatology&part_of_day=morning", headers=P1).json()
    assert len(free) == 3
    r = appt.post("/v1/appointments", json={"slot_id": free[0]["slot_id"], "patient_id": "P-000001", "channel": "agent"}, headers=P1)
    assert r.status_code == 201
    appt.rt.relay.relay_once()
    ev = published(bus, "AppointmentBooked")[0]
    assert ev["data"]["appointment_id"] == r.json()["appointment_id"] and ev["patient_ref"].startswith("p_")
    after = appt.get(f"/v1/appointments/slots?date={TOMORROW}&department=dermatology", headers=P1).json()
    assert free[0]["slot_id"] not in [x["slot_id"] for x in after]


def test_patient_cannot_book_for_someone_else(appt):
    r = appt.post("/v1/appointments", json={"slot_id": first_slot(appt), "patient_id": "P-000002"}, headers=P1)
    assert r.status_code == 403


def test_cancel_releases_slot_and_offers_waitlist(appt, bus):
    sid = first_slot(appt)
    appt.post("/v1/waitlist", json={"patient_id": "P-000002", "department": "dermatology", "preferred_date": str(TOMORROW)},
              headers=bearer("patient", patient_id="P-000002"))
    a = appt.post("/v1/appointments", json={"slot_id": sid, "patient_id": "P-000001"}, headers=P1).json()
    assert appt.post(f"/v1/appointments/{a['appointment_id']}/cancel", headers=P1).json()["status"] == "cancelled"
    appt.rt.relay.relay_once()
    assert published(bus, "AppointmentCancelled") and published(bus, "WaitlistSlotOffered")
    again = appt.post("/v1/appointments", json={"slot_id": sid, "patient_id": "P-000001"}, headers=P1)
    assert again.status_code == 201


def test_reschedule_and_checkin_flow(appt, bus):
    slots = sorted(appt.rt.doctors.slots)
    a = appt.post("/v1/appointments", json={"slot_id": slots[0], "patient_id": "P-000001"}, headers=P1).json()
    r = appt.put(f"/v1/appointments/{a['appointment_id']}", json={"slot_id": slots[1]}, headers=P1)
    assert r.status_code == 200 and r.json()["slot_id"] == slots[1]
    c = appt.post(f"/v1/appointments/{a['appointment_id']}/checkin", headers=bearer("receptionist"))
    assert c.json()["status"] == "checked_in"
    st = appt.post(f"/v1/appointments/{a['appointment_id']}/start", headers=bearer("doctor", staff_id="D-002"))
    assert st.status_code == 200 and st.json()["wait_ms"] >= 0
    appt.rt.relay.relay_once()
    assert published(bus, "PatientCheckedIn") and published(bus, "AppointmentRescheduled")


def test_booking_survives_doctor_service_outage_via_cache(appt):
    appt.get(f"/v1/appointments/slots?date={TOMORROW}&department=dermatology", headers=P1)
    appt.rt.doctors.down = True
    r = appt.post("/v1/appointments", json={"slot_id": first_slot(appt), "patient_id": "P-000001"}, headers=P1)
    assert r.status_code == 201


def test_t1_twenty_parallel_bookings_exactly_one_wins():
    """Acceptance test T1 on a real file database with concurrent connections."""
    path = os.path.join(tempfile.mkdtemp(), "appt.db")
    app = create_app(f"sqlite:///{path}", InMemoryBus(), start_workers=False)
    with TestClient(app) as c:
        app.state.runtime.doctors = FakeDirectory()
        sid = sorted(app.state.runtime.doctors.slots)[0]
        hdr = bearer("receptionist")

        def book(i):
            return c.post("/v1/appointments", json={"slot_id": sid, "patient_id": f"P-{i:06d}", "channel": "reception"},
                          headers=hdr).status_code

        with ThreadPoolExecutor(max_workers=20) as ex:
            codes = list(ex.map(book, range(1, 21)))
    assert codes.count(201) == 1 and codes.count(409) == 19, codes
