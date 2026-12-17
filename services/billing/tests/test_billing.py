import os

from .conftest import bearer, deliver, published

BO = bearer("billing_officer")
os.environ.setdefault("INVOICE_DIR", "/tmp/sh-invoices-test")


def opd_flow(client, bus):
    deliver(client, bus, "emr-events", "EncounterClosed",
            {"encounter_id": "E-1", "patient_id": "P-000001", "services": ["consultation"]}, patient_id="P-000001")
    deliver(client, bus, "lab-events", "LabResultReady",
            {"order_id": "LO-1", "patient_id": "P-000001", "tests": ["HB", "K"], "abnormal": False, "result_ref": "x"})
    deliver(client, bus, "pharmacy-events", "MedicationDispensed",
            {"prescription_id": "RX-1", "patient_id": "P-000001",
             "items": [{"drug_code": "AMOX500", "units": 15, "unit_price": 6.5, "amount": 97.5}], "total": 97.5})


def test_opd_invoice_reconciles_and_pdf(client, bus):
    opd_flow(client, bus)
    inv = client.post("/v1/invoices", json={"patient_id": "P-000001", "type": "opd"}, headers=BO)
    assert inv.status_code == 201
    j = inv.json()
    assert j["subtotal"] == 800 + 150 + 180 + 97.5
    assert j["tax"] == round(97.5 * 0.12, 2) and j["total"] == round(j["subtotal"] + j["tax"], 2)
    assert round(sum(ln["amount"] for ln in j["lines"]), 2) == j["subtotal"]
    pdf = client.get(f"/v1/invoices/{j['invoice_id']}/pdf", headers=BO)
    assert pdf.content.startswith(b"%PDF")
    client.rt.relay.relay_once()
    assert published(bus, "InvoiceGenerated")


def test_duplicate_event_does_not_double_charge(client, bus):
    from shcommon.events import build_envelope
    env = build_envelope("EncounterClosed", {"encounter_id": "E-9", "patient_id": "P-000002", "services": ["consultation"]})
    client.rt.consumer.register_with(bus)
    bus.publish("emr-events", env)
    bus.publish("emr-events", env)
    client.rt.consumer.process_pending()
    assert len(client.get("/v1/charges?patient_id=P-000002", headers=BO).json()) == 1


def test_ipd_flow_and_claim_precheck(client, bus):
    deliver(client, bus, "bed-events", "PatientAdmitted",
            {"admission_id": "ADM-1", "patient_id": "P-000001", "bed_id": "B-1", "ward": "general-a", "ward_type": "general",
             "admitted_at": "2026-12-10T10:00:00"}, patient_id="P-000001")
    deliver(client, bus, "bed-events", "PatientDischarged",
            {"admission_id": "ADM-1", "patient_id": "P-000001", "bed_id": "B-1", "discharged_at": "2026-12-13T09:00:00"})
    inv = client.post("/v1/invoices", json={"patient_id": "P-000001", "type": "ipd", "admission_id": "ADM-1"}, headers=BO).json()
    assert inv["total"] == 3 * 2000
    pc = client.post("/v1/claims/precheck", json={"invoice_id": inv["invoice_id"], "documents": ["id_proof"]}, headers=BO).json()
    missing = {f["item"] for f in pc["findings"] if f["type"] == "missing_document"}
    assert pc["ready"] is False and {"discharge_summary", "policy_card", "admission_note"} <= missing  # T7
    assert client.post(f"/v1/claims/{pc['claim_id']}/submit", headers=BO).status_code == 422
    ok = client.post("/v1/claims/precheck", json={"invoice_id": inv["invoice_id"], "diagnosis_codes": ["J18.9"],
                                                   "documents": ["id_proof", "policy_card", "discharge_summary", "admission_note"]},
                     headers=BO).json()
    assert ok["ready"] is True
    assert client.post(f"/v1/claims/{ok['claim_id']}/submit", headers=BO).json()["status"] == "accepted"


def test_admission_cancel_compensation_voids_charges(client, bus):
    deliver(client, bus, "bed-events", "PatientAdmitted",
            {"admission_id": "ADM-2", "patient_id": "P-000002", "bed_id": "B-2", "ward": "general-a",
             "admitted_at": "2026-12-10T10:00:00"})
    deliver(client, bus, "emr-events", "EncounterClosed",
            {"encounter_id": "E-5", "patient_id": "P-000002", "admission_id": "ADM-2", "services": ["consultation"]})
    deliver(client, bus, "bed-events", "AdmissionCancelled", {"admission_id": "ADM-2", "patient_id": "P-000002"})
    assert client.get("/v1/charges?patient_id=P-000002&status=voided", headers=BO).json()


def test_patient_reads_only_own_invoice(client, bus):
    opd_flow(client, bus)
    iid = client.post("/v1/invoices", json={"patient_id": "P-000001", "type": "opd"}, headers=BO).json()["invoice_id"]
    assert client.get(f"/v1/invoices/{iid}", headers=bearer("patient", patient_id="P-000001")).status_code == 200
    assert client.get(f"/v1/invoices/{iid}", headers=bearer("patient", patient_id="P-000002")).status_code == 403
