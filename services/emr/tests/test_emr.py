from .conftest import bearer, deliver, published

DOC = bearer("doctor", staff_id="D-001")
NURSE = bearer("nurse")


def open_enc(client):
    return client.post("/v1/encounters", json={"patient_id": "P-000001", "department": "general_medicine"}, headers=DOC).json()["encounter_id"]


def test_checkin_event_opens_encounter(client, bus):
    deliver(client, bus, "appointment-events", "PatientCheckedIn",
            {"appointment_id": "A-1", "patient_id": "P-000001", "doctor_id": "D-001", "department": "dermatology", "time": "x"},
            patient_id="P-000001")
    encs = client.get("/v1/encounters?patient_id=P-000001", headers=DOC).json()
    assert len(encs) == 1 and encs[0]["appointment_id"] == "A-1"
    # duplicate delivery does not create a second encounter
    deliver(client, bus, "appointment-events", "PatientCheckedIn",
            {"appointment_id": "A-1", "patient_id": "P-000001", "time": "x"}, patient_id="P-000001")
    assert len(client.get("/v1/encounters?patient_id=P-000001", headers=DOC).json()) == 1


def test_orders_and_prescriptions_publish_events(client, bus):
    eid = open_enc(client)
    assert client.post(f"/v1/encounters/{eid}/orders", json={"tests": ["cbc", "glucose_f"]}, headers=DOC).status_code == 201
    rx = client.post("/v1/prescriptions", json={"encounter_id": eid, "items": [
        {"drug_code": "AMOX500", "dose_mg": 500, "frequency": "TDS", "days": 5}]}, headers=DOC)
    assert rx.status_code == 201
    client.rt.relay.relay_once()
    assert published(bus, "LabOrdered")[0]["data"]["tests"] == ["CBC", "GLUCOSE_F"]
    assert published(bus, "PrescriptionIssued")


def test_note_amendment_keeps_history(client):
    eid = open_enc(client)
    nid = client.post(f"/v1/encounters/{eid}/notes", json={"kind": "findings", "text": "first"}, headers=DOC).json()["note_id"]
    client.put(f"/v1/notes/{nid}", json={"text": "second", "reason": "typo fix"}, headers=DOC)
    hist = client.get(f"/v1/notes/{nid}/history", headers=DOC).json()
    assert [h["text"] for h in hist] == ["first", "second"]


def test_nurse_cannot_prescribe_or_write_findings(client):
    eid = open_enc(client)
    assert client.post("/v1/prescriptions", json={"encounter_id": eid, "items": [
        {"drug_code": "X1", "dose_mg": 1, "frequency": "OD", "days": 1}]}, headers=NURSE).status_code == 403
    assert client.post(f"/v1/encounters/{eid}/notes", json={"kind": "findings", "text": "x"}, headers=NURSE).status_code == 403
    assert client.post(f"/v1/encounters/{eid}/vitals", json={"pulse": 80, "spo2": 98}, headers=NURSE).status_code == 201


def test_summary_requires_doctor_approval_before_patient_sees_it(client):
    eid = open_enc(client)
    sid = client.post(f"/v1/encounters/{eid}/summaries", json={"kind": "encounter", "statements": [
        {"text": "Pulse 80", "source": "vitals:1"}]}, headers=bearer("system")).json()["summary_id"]
    pat = bearer("patient", patient_id="P-000001")
    assert client.get("/v1/patients/P-000001/summaries", headers=pat).json() == []
    client.post(f"/v1/summaries/{sid}/decision", json={"approve": True}, headers=DOC)
    assert len(client.get("/v1/patients/P-000001/summaries", headers=pat).json()) == 1
    assert client.get("/v1/patients/P-000002/summaries", headers=pat).status_code == 403


def test_lab_result_event_updates_order(client, bus):
    eid = open_enc(client)
    oid = client.post(f"/v1/encounters/{eid}/orders", json={"tests": ["K"]}, headers=DOC).json()["order_id"]
    deliver(client, bus, "lab-events", "LabResultReady", {"order_id": oid, "result_ref": "R-1", "abnormal": True})
    rec = client.get(f"/v1/encounters/{eid}", headers=DOC).json()
    assert rec["lab_orders"][0]["status"] == "resulted" and rec["lab_orders"][0]["abnormal"] is True
