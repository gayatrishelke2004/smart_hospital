#!/usr/bin/env python3
"""Event catalogue -> JSON Schemas (events/schemas) and catalogue.md (section 4.2).

    python events/build_schemas.py

Contract rule: producers must emit every `required` field; consumers may rely only on them.
Adding optional fields is non-breaking; removing/renaming a field needs event_version + 1.
"""
from __future__ import annotations

import json
from pathlib import Path

S, I, N, B, A, O = "string", "integer", "number", "boolean", "array", "object"
EVENTS: dict[str, dict] = {
    "PatientRegistered": {"producer": "patient", "consumers": "billing, emr, notification", "data": {"patient_id": S}},
    "AppointmentBooked": {"producer": "appointment", "consumers": "notification, doctor-staff, operations agent",
                          "data": {"appointment_id": S, "patient_id": S, "doctor_id": S, "department": S, "slot_id": S, "slot": S, "channel": S}},
    "AppointmentRescheduled": {"producer": "appointment", "consumers": "notification, doctor-staff",
                               "data": {"appointment_id": S, "patient_id": S, "doctor_id": S, "slot_id": S, "slot": S, "old_slot_id": S, "old_slot": S}},
    "AppointmentCancelled": {"producer": "appointment", "consumers": "notification, doctor-staff",
                             "data": {"appointment_id": S, "patient_id": S, "slot_id": S, "slot": S}},
    "AppointmentNoShow": {"producer": "appointment", "consumers": "operations agent", "data": {"appointment_id": S, "patient_id": S, "department": S}},
    "WaitlistSlotOffered": {"producer": "appointment", "consumers": "notification",
                            "data": {"waitlist_id": I, "patient_id": S, "slot_id": S, "slot": S, "department": S}},
    "PatientCheckedIn": {"producer": "appointment", "consumers": "emr (opens encounter), operations agent",
                         "data": {"appointment_id": S, "patient_id": S, "time": S}},
    "LabOrdered": {"producer": "emr", "consumers": "lab", "data": {"order_id": S, "encounter_id": S, "patient_id": S, "tests": A}},
    "PrescriptionIssued": {"producer": "emr", "consumers": "pharmacy, pharmacy safety agent",
                           "data": {"prescription_id": S, "encounter_id": S, "patient_id": S, "items": A}},
    "EncounterClosed": {"producer": "emr", "consumers": "billing, clinical documentation agent",
                        "data": {"encounter_id": S, "patient_id": S, "services": A}},
    "LabResultReady": {"producer": "lab", "consumers": "emr, notification, billing, lab results agent",
                       "data": {"order_id": S, "result_ref": S, "abnormal": B, "patient_id": S, "tests": A}},
    "CriticalLabValueDetected": {"producer": "lab", "consumers": "notification, lab results agent",
                                 "data": {"alert_id": I, "order_id": S, "test": S, "value": N, "patient_id": S}},
    "CriticalLabValueAcknowledged": {"producer": "lab", "consumers": "(dashboards)", "data": {"alert_id": I, "order_id": S, "within_target": B}},
    "MedicationDispensed": {"producer": "pharmacy", "consumers": "billing, emr", "data": {"prescription_id": S, "patient_id": S, "items": A, "total": N}},
    "StockBelowReorderLevel": {"producer": "pharmacy", "consumers": "notification, operations agent", "data": {"drug_id": S, "level": I}},
    "PatientAdmitted": {"producer": "bed-ward", "consumers": "billing, emr, notification, operations agent",
                        "data": {"admission_id": S, "patient_id": S, "bed_id": S, "ward": S, "admitted_at": S}},
    "PatientTransferred": {"producer": "bed-ward", "consumers": "(audit)", "data": {"admission_id": S, "patient_id": S, "from_bed": S, "bed_id": S}},
    "PatientDischarged": {"producer": "bed-ward", "consumers": "billing, emr, notification, operations agent",
                          "data": {"admission_id": S, "patient_id": S, "bed_id": S, "discharged_at": S}},
    "AdmissionCancelled": {"producer": "bed-ward", "consumers": "billing (compensation)", "data": {"admission_id": S, "patient_id": S}},
    "InvoiceGenerated": {"producer": "billing", "consumers": "notification", "data": {"invoice_id": S, "patient_id": S, "amount": N, "type": S}},
    "PaymentReceived": {"producer": "billing", "consumers": "notification", "data": {"invoice_id": S, "patient_id": S, "amount": N}},
}
ENVELOPE = {
    "type": O, "additionalProperties": False,
    "required": ["event_id", "event_type", "event_version", "occurred_at", "producer", "correlation_id", "data"],
    "properties": {
        "event_id": {"type": S, "minLength": 8}, "event_type": {"type": S}, "event_version": {"type": I, "minimum": 1},
        "occurred_at": {"type": S, "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"}, "producer": {"type": S},
        "correlation_id": {"type": S}, "traceparent": {"type": ["string", "null"]},
        "patient_ref": {"type": ["string", "null"], "pattern": "^p_[0-9a-f]{12}$"}, "data": {"type": O},
    },
}
# fields that must never appear in an event (no clinical free text, no names/contacts)
FORBIDDEN = ["first_name", "last_name", "name", "phone", "email", "address", "notes", "text", "diagnosis", "complaint"]


def schema_for(et: str, spec: dict) -> dict:
    data = {"type": O, "required": list(spec["data"]), "properties": {k: {"type": v} for k, v in spec["data"].items()},
            "not": {"anyOf": [{"required": [f]} for f in FORBIDDEN]}}
    env = json.loads(json.dumps(ENVELOPE))
    env["properties"]["event_type"] = {"const": et}
    env["properties"]["data"] = data
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": f"https://smarthospital.example/events/{et}.json",
            "title": et, "description": f"Producer: {spec['producer']}. Consumers: {spec['consumers']}.", **env}


def main() -> None:
    here = Path(__file__).parent
    (here / "schemas").mkdir(exist_ok=True)
    rows = ["# Event catalogue", "", "Generated by `events/build_schemas.py`. Envelope: section 4.3; topics: `common/shcommon/events.py`.", "",
            "| Event | Producer | Consumers | Required data fields |", "|---|---|---|---|"]
    for et, spec in EVENTS.items():
        (here / "schemas" / f"{et}.json").write_text(json.dumps(schema_for(et, spec), indent=2))
        rows.append(f"| {et} | {spec['producer']} | {spec['consumers']} | {', '.join(spec['data'])} |")
    (here / "catalogue.md").write_text("\n".join(rows) + "\n")
    print(f"{len(EVENTS)} schemas written")


if __name__ == "__main__":
    main()
