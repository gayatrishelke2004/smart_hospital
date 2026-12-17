from datetime import date, timedelta

from .conftest import bearer, deliver


def next_weekday() -> date:
    d = date.today() + timedelta(days=1)
    while d.weekday() == 6:
        d += timedelta(days=1)
    return d


def test_departments_and_slots(client):
    h = bearer("patient", patient_id="P-000001")
    assert any(d["id"] == "dermatology" for d in client.get("/v1/departments", headers=h).json())
    slots = client.get(f"/v1/slots?date={next_weekday()}&department=dermatology", headers=h).json()
    assert len(slots) > 10 and all(s["department"] == "dermatology" for s in slots)


def test_block_slot_hides_it(client):
    day = next_weekday()
    h = bearer("administrator")
    first = client.get(f"/v1/slots?date={day}&doctor_id=D-002", headers=h).json()[0]
    assert client.put(f"/v1/slots/{first['slot_id']}/block", json={"blocked": True}, headers=h).status_code == 200
    again = client.get(f"/v1/slots?date={day}&doctor_id=D-002", headers=h).json()
    assert first["slot_id"] not in [s["slot_id"] for s in again]


def test_patient_cannot_manage_schedule(client):
    r = client.post("/v1/doctors/D-001/schedule", json={"weekday": 1, "start_time": "18:00", "end_time": "19:00"},
                    headers=bearer("patient", patient_id="P-000001"))
    assert r.status_code == 403


def test_booking_event_marks_slot(client, bus):
    day = next_weekday()
    sid = client.get(f"/v1/slots?date={day}&doctor_id=D-001", headers=bearer("doctor")).json()[0]["slot_id"]
    deliver(client, bus, "appointment-events", "AppointmentBooked",
            {"appointment_id": "A-1", "doctor_id": "D-001", "slot_id": sid, "slot": "x"}, patient_id="P-000001")
    view = client.get(f"/v1/doctors/D-001/slots?date={day}", headers=bearer("doctor")).json()
    assert next(v for v in view if v["slot_id"] == sid)["booked"] is True
