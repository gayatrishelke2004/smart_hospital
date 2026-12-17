from datetime import timedelta

from app.api import check_late_alerts
from app.models import CriticalAlert

from .conftest import bearer, deliver, published

TECH = bearer("lab_technician")
DOC = bearer("doctor", staff_id="D-001")


def order(client, bus, oid="LO-1", tests=("CBC", "K")):
    deliver(client, bus, "emr-events", "LabOrdered", {"order_id": oid, "encounter_id": "E-1", "patient_id": "P-000001",
                                                      "doctor_id": "D-001", "tests": list(tests)}, patient_id="P-000001")


def test_panel_expansion_and_normal_result(client, bus):
    order(client, bus)
    o = client.get("/v1/lab/orders/LO-1", headers=TECH).json()
    assert o["tests"] == ["HB", "WBC", "PLT", "K"]
    r = client.post("/v1/lab/orders/LO-1/results", json={"results": [{"test_code": "HB", "value": 13.5}]}, headers=TECH)
    assert r.status_code == 201 and r.json()["abnormal"] is False


def test_abnormal_flag_and_critical_event(client, bus):
    order(client, bus)
    r = client.post("/v1/lab/orders/LO-1/results",
                    json={"results": [{"test_code": "HB", "value": 10.1}, {"test_code": "K", "value": 7.0}]}, headers=TECH).json()
    flags = {x["test_code"]: x["flag"] for x in r["results"]}
    assert flags == {"HB": "low", "K": "critical_high"} and r["critical"] == 1
    client.rt.relay.relay_once()
    assert published(bus, "LabResultReady")[0]["data"]["abnormal"] is True
    crit = published(bus, "CriticalLabValueDetected")[0]
    assert crit["data"]["test"] == "K"


def test_ack_and_late_detection(client, bus):
    order(client, bus)
    client.post("/v1/lab/orders/LO-1/results", json={"results": [{"test_code": "K", "value": 7.2}]}, headers=TECH)
    alerts = client.get("/v1/lab/critical", headers=DOC).json()
    assert alerts[0]["status"] == "raised"
    ack = client.post(f"/v1/lab/critical/{alerts[0]['alert_id']}/ack", headers=DOC).json()
    assert ack["status"] == "acknowledged" and ack["within_target"] is True
    # a second, unacknowledged alert becomes late after the target time
    order(client, bus, "LO-2", ("K",))
    client.post("/v1/lab/orders/LO-2/results", json={"results": [{"test_code": "K", "value": 2.0}]}, headers=TECH)
    with client.rt.db.session() as s:
        a = s.query(CriticalAlert).filter_by(order_id="LO-2").one()
        a.raised_at = a.raised_at - timedelta(hours=1)
    assert check_late_alerts(client.rt) == 1


def test_patient_sees_results_only_after_release(client, bus):
    order(client, bus)
    client.post("/v1/lab/orders/LO-1/results", json={"results": [{"test_code": "HB", "value": 11.0}]}, headers=TECH)
    pat = bearer("patient", patient_id="P-000001")
    assert client.get("/v1/lab/patients/P-000001/released", headers=pat).json() == []
    eid = client.post("/v1/lab/orders/LO-1/explanations", json={"text": "Your haemoglobin is slightly below the usual range."},
                      headers=bearer("system")).json()["explanation_id"]
    assert client.post(f"/v1/lab/explanations/{eid}/decision", json={"release": True}, headers=DOC).json()["status"] == "released"
    rel = client.get("/v1/lab/patients/P-000001/released", headers=pat).json()
    assert len(rel) == 1 and rel[0]["results"][0]["test_code"] == "HB"


def test_unordered_test_rejected(client, bus):
    order(client, bus, tests=("K",))
    r = client.post("/v1/lab/orders/LO-1/results", json={"results": [{"test_code": "HB", "value": 13}]}, headers=TECH)
    assert r.status_code == 422
