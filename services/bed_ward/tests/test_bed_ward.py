from .conftest import bearer, published

N = bearer("nurse")


def test_admit_transfer_discharge(client, bus):
    a = client.post("/v1/admissions", json={"patient_id": "P-000001", "ward_id": "general-a"}, headers=N)
    assert a.status_code == 201
    aid, bed = a.json()["admission_id"], a.json()["bed_id"]
    t = client.post(f"/v1/admissions/{aid}/transfer", json={"to_bed_id": "B-icu-01"}, headers=N)
    assert t.status_code == 200 and t.json()["ward_id"] == "icu"
    beds = {b["bed_id"]: b["status"] for b in client.get("/v1/beds", headers=N).json()}
    assert beds[bed] == "cleaning" and beds["B-icu-01"] == "occupied"
    d = client.post(f"/v1/admissions/{aid}/discharge", headers=N)
    assert d.json()["status"] == "discharged"
    client.rt.relay.relay_once()
    assert published(bus, "PatientAdmitted") and published(bus, "PatientTransferred") and published(bus, "PatientDischarged")


def test_one_patient_per_bed(client):
    client.post("/v1/admissions", json={"patient_id": "P-000001", "bed_id": "B-general-a-01"}, headers=N)
    r = client.post("/v1/admissions", json={"patient_id": "P-000002", "bed_id": "B-general-a-01"}, headers=N)
    assert r.status_code == 409


def test_one_active_admission_per_patient(client):
    client.post("/v1/admissions", json={"patient_id": "P-000001", "ward_id": "general-a"}, headers=N)
    assert client.post("/v1/admissions", json={"patient_id": "P-000001", "ward_id": "general-b"}, headers=N).status_code == 409


def test_cancel_admission_compensates(client, bus):
    aid = client.post("/v1/admissions", json={"patient_id": "P-000002", "ward_id": "paeds"}, headers=N).json()["admission_id"]
    assert client.post(f"/v1/admissions/{aid}/cancel", headers=N).json()["status"] == "cancelled"
    client.rt.relay.relay_once()
    assert published(bus, "AdmissionCancelled")
    occ = client.get("/v1/occupancy", headers=bearer("administrator")).json()
    assert occ["occupied"] == 0


def test_receptionist_cannot_admit(client):
    assert client.post("/v1/admissions", json={"patient_id": "P-1", "ward_id": "icu"}, headers=bearer("receptionist")).status_code == 403
