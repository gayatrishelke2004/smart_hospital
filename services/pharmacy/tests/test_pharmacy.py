from .conftest import bearer, deliver, published

PH = bearer("pharmacist")


def issue(client, bus, rx="RX-1", items=None):
    items = items or [{"drug_code": "AMOX500", "dose_mg": 500, "frequency": "TDS", "days": 5}]
    deliver(client, bus, "emr-events", "PrescriptionIssued",
            {"prescription_id": rx, "patient_id": "P-000001", "items": items, "encounter_id": "E-1"}, patient_id="P-000001")


def test_verify_and_dispense_reduces_stock(client, bus):
    issue(client, bus)
    assert client.get("/v1/pharmacy/queue", headers=PH).json()[0]["prescription_id"] == "RX-1"
    before = client.get("/v1/pharmacy/drugs/AMOX500", headers=PH).json()["stock"]
    assert client.post("/v1/pharmacy/queue/RX-1/verify", json={"decision": "approve"}, headers=PH).status_code == 200
    d = client.post("/v1/pharmacy/dispense", json={"prescription_id": "RX-1"}, headers=PH)
    assert d.status_code == 201 and d.json()["items"][0]["units"] == 15
    assert client.get("/v1/pharmacy/drugs/AMOX500", headers=PH).json()["stock"] == before - 15
    client.rt.relay.relay_once()
    assert published(bus, "MedicationDispensed")[0]["data"]["total"] == 97.5


def test_cannot_dispense_unverified(client, bus):
    issue(client, bus)
    assert client.post("/v1/pharmacy/dispense", json={"prescription_id": "RX-1"}, headers=PH).status_code == 409


def test_high_severity_warning_requires_override_reason(client, bus):
    issue(client, bus)
    client.post("/v1/pharmacy/queue/RX-1/warnings", json={"warnings": [
        {"type": "allergy", "severity": "high", "message": "penicillin allergy", "source": "allergy:1"}]}, headers=bearer("system"))
    assert client.post("/v1/pharmacy/queue/RX-1/verify", json={"decision": "approve"}, headers=PH).status_code == 422
    assert client.post("/v1/pharmacy/queue/RX-1/verify", json={"decision": "override"}, headers=PH).status_code == 422
    ok = client.post("/v1/pharmacy/queue/RX-1/verify", json={"decision": "override", "reason": "Confirmed with doctor; switched",
                                                              "adjusted_items": [{"drug_code": "AZI500", "dose_mg": 500,
                                                                                  "frequency": "OD", "days": 3}]}, headers=PH)
    assert ok.status_code == 200 and ok.json()["items"][0]["drug_code"] == "AZI500"


def test_low_stock_event(client, bus):
    issue(client, bus, items=[{"drug_code": "WARF5", "dose_mg": 5, "frequency": "OD", "days": 1}])
    client.post("/v1/pharmacy/queue/RX-1/verify", json={"decision": "approve"}, headers=PH)
    client.post("/v1/pharmacy/dispense", json={"prescription_id": "RX-1"}, headers=PH)
    client.rt.relay.relay_once()
    assert published(bus, "StockBelowReorderLevel")[0]["data"]["drug_id"] == "WARF5"


def test_doctor_cannot_dispense(client, bus):
    assert client.post("/v1/pharmacy/dispense", json={"prescription_id": "RX-1"}, headers=bearer("doctor")).status_code == 403
