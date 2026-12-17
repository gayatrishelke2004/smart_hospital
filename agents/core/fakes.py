"""Synthetic in-memory backend implementing every agent tool (tests, evaluation, offline demo).

It enforces the same patient-scope rule as the services, so privacy tests are meaningful.
All data is fictional.
"""
from __future__ import annotations

import copy
import re
from datetime import date, datetime, time, timedelta
from typing import Any

from shcommon.errors import AuthForbiddenError, ConflictError, NotFoundError, ValidationError

from .tools import ToolClient
from .types import Caller

DEPARTMENTS = ["general_medicine", "dermatology", "cardiology", "orthopaedics", "paediatrics", "ent"]
DOCTOR_BY_DEPT = {"general_medicine": "D-001", "dermatology": "D-002", "cardiology": "D-004", "orthopaedics": "D-005",
                  "paediatrics": "D-006", "ent": "D-007"}
DRUGS = {
    "AMOX500": {"code": "AMOX500", "name": "Amoxicillin 500 mg", "class": "penicillin", "strength_mg": 500, "max_daily_mg": 3000, "stock": 400, "reorder_level": 100},
    "AZI500": {"code": "AZI500", "name": "Azithromycin 500 mg", "class": "macrolide", "strength_mg": 500, "max_daily_mg": 500, "stock": 120, "reorder_level": 40},
    "CLAR500": {"code": "CLAR500", "name": "Clarithromycin 500 mg", "class": "macrolide", "strength_mg": 500, "max_daily_mg": 1000, "stock": 60, "reorder_level": 30},
    "PCM500": {"code": "PCM500", "name": "Paracetamol 500 mg", "class": "analgesic", "strength_mg": 500, "max_daily_mg": 4000, "stock": 2000, "reorder_level": 300},
    "IBU400": {"code": "IBU400", "name": "Ibuprofen 400 mg", "class": "nsaid", "strength_mg": 400, "max_daily_mg": 2400, "stock": 800, "reorder_level": 200},
    "ASP75": {"code": "ASP75", "name": "Aspirin 75 mg", "class": "nsaid", "strength_mg": 75, "max_daily_mg": 300, "stock": 900, "reorder_level": 200},
    "WARF5": {"code": "WARF5", "name": "Warfarin 5 mg", "class": "anticoagulant", "strength_mg": 5, "max_daily_mg": 15, "stock": 45, "reorder_level": 50},
    "ATOR20": {"code": "ATOR20", "name": "Atorvastatin 20 mg", "class": "statin", "strength_mg": 20, "max_daily_mg": 80, "stock": 500, "reorder_level": 100},
    "SIMV40": {"code": "SIMV40", "name": "Simvastatin 40 mg", "class": "statin", "strength_mg": 40, "max_daily_mg": 80, "stock": 300, "reorder_level": 100},
    "LISI10": {"code": "LISI10", "name": "Lisinopril 10 mg", "class": "ace_inhibitor", "strength_mg": 10, "max_daily_mg": 80, "stock": 400, "reorder_level": 100},
    "PRED10": {"code": "PRED10", "name": "Prednisolone 10 mg", "class": "corticosteroid", "strength_mg": 10, "max_daily_mg": 60, "stock": 250, "reorder_level": 60},
    "MET500": {"code": "MET500", "name": "Metformin 500 mg", "class": "biguanide", "strength_mg": 500, "max_daily_mg": 2550, "stock": 1500, "reorder_level": 300},
    "CETZ10": {"code": "CETZ10", "name": "Cetirizine 10 mg", "class": "antihistamine", "strength_mg": 10, "max_daily_mg": 10, "stock": 600, "reorder_level": 100},
}
RANGES = {"HB": ("Haemoglobin", "g/dL", 12, 16, 7, 20), "K": ("Potassium", "mmol/L", 3.5, 5.1, 2.8, 6.2),
          "GLU_F": ("Fasting glucose", "mg/dL", 70, 100, 40, 400), "WBC": ("White cell count", "10^9/L", 4, 11, 2, 30),
          "CREAT": ("Creatinine", "mg/dL", 0.6, 1.2, None, 5), "NA": ("Sodium", "mmol/L", 135, 145, 120, 160)}
ICD = re.compile(r"^[A-Z][0-9]{2}(\.[0-9A-Z]{1,4})?$")


def _rx(pid: str, items: list[tuple[str, float, str, int]]) -> dict:
    return {"patient_id": pid, "items": [{"drug_code": c, "dose_mg": d, "frequency": f, "days": n} for c, d, f, n in items], "status": "issued"}


class FakeBackend:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        today = date.today()
        self.slots: dict[str, dict] = {}
        for offset in range(0, 8):
            day = today + timedelta(days=offset)
            if day.weekday() == 6:
                continue
            for dept, doc in DOCTOR_BY_DEPT.items():
                for h, m in ((9, 0), (9, 30), (10, 15), (11, 0), (14, 30), (15, 45)):
                    start = datetime.combine(day, time(h, m))
                    if start <= datetime.now():
                        continue
                    sid = f"SL-{doc}-{start:%Y%m%d%H%M}"
                    self.slots[sid] = {"slot_id": sid, "doctor_id": doc, "department": dept, "start": start.isoformat(timespec="minutes"),
                                       "end": (start + timedelta(minutes=15)).isoformat(timespec="minutes"), "status": "available"}
        self.appointments: dict[str, dict] = {}
        self.allergies = {"P-000001": [{"source": "allergy:1", "substance": "Penicillin", "severity": "severe", "reaction": "rash"}],
                          "P-000002": [], "P-000003": [{"source": "allergy:3", "substance": "NSAIDs", "severity": "moderate", "reaction": "wheeze"}]}
        self.vitals = {"P-000001": {"temp_c": 37.1, "pulse": 82, "resp_rate": 16, "bp_sys": 122, "bp_dia": 78, "spo2": 98},
                       "P-000002": {"temp_c": 38.9, "pulse": 112, "resp_rate": 22, "bp_sys": 104, "bp_dia": 66, "spo2": 94},
                       "P-000003": {"temp_c": 36.8, "pulse": 74, "resp_rate": 14, "bp_sys": 118, "bp_dia": 76, "spo2": 99}}
        self.encounters = {
            "E-100": {"encounter_id": "E-100", "patient_id": "P-000002", "status": "open", "department": "general_medicine", "admission_id": "ADM-100",
                      "opened_at": "2026-12-14T09:10:00", "allergies": [],
                      "vitals": [{"source": "vitals:11", "temp_c": 38.9, "pulse": 112, "resp_rate": 22, "bp": "104/66", "spo2": 94, "recorded_at": "2026-12-14T09:15:00"},
                                 {"source": "vitals:15", "temp_c": 37.0, "pulse": 84, "resp_rate": 16, "bp": "118/74", "spo2": 98, "recorded_at": "2026-12-16T09:00:00"}],
                      "notes": [{"source": "note:21:v1", "kind": "complaint", "text": "Fever and productive cough for 4 days."},
                                {"source": "note:22:v2", "kind": "findings", "text": "Crackles at right lung base."},
                                {"source": "note:23:v1", "kind": "plan", "text": "IV antibiotics, chest X-ray, review in 48 hours."},
                                {"source": "note:24:v1", "kind": "progress", "text": "Afebrile for 24 hours, eating well."}],
                      "diagnoses": [{"source": "diagnosis:31", "code": "J18.9", "description": "Pneumonia, unspecified organism"}],
                      "lab_orders": [{"source": "lab_order:LO-100", "order_id": "LO-100", "tests": ["HB", "WBC", "K"], "status": "resulted", "abnormal": True, "result_ref": "R-1"}],
                      "prescriptions": [{"source": "prescription:RX-104", "prescription_id": "RX-104", "items": [{"drug_code": "AZI500", "dose_mg": 500, "frequency": "OD", "days": 5}], "status": "dispensed"}]},
            "E-200": {"encounter_id": "E-200", "patient_id": "P-000001", "status": "open", "department": "dermatology", "admission_id": None,
                      "opened_at": "2026-12-17T10:00:00", "allergies": [{"source": "allergy:1", "substance": "Penicillin", "severity": "severe", "reaction": "rash"}],
                      "vitals": [{"source": "vitals:40", "temp_c": 37.0, "pulse": 80, "resp_rate": 16, "bp": "120/80", "spo2": 98, "recorded_at": "2026-12-17T10:05:00"}],
                      "notes": [{"source": "note:41:v1", "kind": "complaint", "text": "Itchy rash on both forearms for 2 weeks."},
                                {"source": "note:42:v1", "kind": "plan", "text": "Topical emollient; review in 2 weeks."}],
                      "diagnoses": [{"source": "diagnosis:43", "code": "L30.9", "description": "Dermatitis, unspecified"}],
                      "lab_orders": [], "prescriptions": []},
        }
        self.results = {
            "LO-100": {"order_id": "LO-100", "patient_id": "P-000002", "doctor_id": "D-001", "status": "resulted", "tests": ["HB", "WBC", "K"],
                       "results": [{"source": "lab_result:1", "test_code": "HB", "name": "Haemoglobin", "value": 11.2, "unit": "g/dL", "flag": "low", "reference": "12-16 g/dL"},
                                   {"source": "lab_result:2", "test_code": "WBC", "name": "White cell count", "value": 13.5, "unit": "10^9/L", "flag": "high", "reference": "4-11 10^9/L"},
                                   {"source": "lab_result:3", "test_code": "K", "name": "Potassium", "value": 4.2, "unit": "mmol/L", "flag": "normal", "reference": "3.5-5.1 mmol/L"}]},
            "LO-300": {"order_id": "LO-300", "patient_id": "P-000003", "doctor_id": "D-004", "status": "resulted", "tests": ["K"],
                       "results": [{"source": "lab_result:9", "test_code": "K", "name": "Potassium", "value": 6.9, "unit": "mmol/L", "flag": "critical_high", "reference": "3.5-5.1 mmol/L"}]},
            "LO-301": {"order_id": "LO-301", "patient_id": "P-000001", "doctor_id": "D-002", "status": "resulted", "tests": ["GLU_F"],
                       "results": [{"source": "lab_result:10", "test_code": "GLU_F", "name": "Fasting glucose", "value": 88, "unit": "mg/dL", "flag": "normal", "reference": "70-100 mg/dL"}]},
        }
        self.prescriptions = {
            "RX-100": _rx("P-000002", [("WARF5", 5, "OD", 30), ("IBU400", 400, "TDS", 5)]),
            "RX-101": _rx("P-000001", [("AMOX500", 500, "TDS", 5)]),
            "RX-102": _rx("P-000002", [("PCM500", 500, "TDS", 3)]),
            "RX-103": _rx("P-000002", [("IBU400", 1200, "TDS", 5)]),
            "RX-105": _rx("P-000002", [("ATOR20", 20, "OD", 30), ("CLAR500", 500, "BD", 7)]),
            "RX-106": _rx("P-000003", [("ASP75", 75, "OD", 30)]),
            "RX-107": _rx("P-000002", [("WARF5", 5, "OD", 400)]),
        }
        self.invoices = {
            "INV-100": {"invoice_id": "INV-100", "patient_id": "P-000002", "type": "ipd", "admission_id": "ADM-100", "subtotal": 9780.0, "tax": 13.2,
                        "total": 9793.2, "paid": 0.0, "balance": 9793.2, "status": "issued",
                        "lines": [{"code": "BED_GENERAL", "description": "Bed charges (general-a)", "kind": "bed", "quantity": 3, "unit_amount": 2000.0, "amount": 6000.0, "tax": 0.0, "source": "charge:1"},
                                  {"code": "CONS_IPD", "description": "Inpatient doctor visit", "kind": "consultation", "quantity": 3, "unit_amount": 1000.0, "amount": 3000.0, "tax": 0.0, "source": "charge:2"},
                                  {"code": "LAB_HB", "description": "Haemoglobin", "kind": "lab", "quantity": 1, "unit_amount": 150.0, "amount": 150.0, "tax": 0.0, "source": "charge:3"},
                                  {"code": "LAB_WBC", "description": "White cell count", "kind": "lab", "quantity": 1, "unit_amount": 150.0, "amount": 150.0, "tax": 0.0, "source": "charge:4"},
                                  {"code": "LAB_K", "description": "Potassium", "kind": "lab", "quantity": 1, "unit_amount": 180.0, "amount": 180.0, "tax": 0.0, "source": "charge:5"},
                                  {"code": "AZI500", "description": "Medicine AZI500", "kind": "pharmacy", "quantity": 5, "unit_amount": 22.0, "amount": 110.0, "tax": 13.2, "source": "charge:6"},
                                  {"code": "REG", "description": "Registration", "kind": "registration", "quantity": 1, "unit_amount": 190.0, "amount": 190.0, "tax": 0.0, "source": "charge:7"}]},
            "INV-200": {"invoice_id": "INV-200", "patient_id": "P-000001", "type": "opd", "admission_id": None, "subtotal": 1000.0, "tax": 0.0, "total": 1000.0,
                        "paid": 0.0, "balance": 1000.0, "status": "issued",
                        "lines": [{"code": "CONS", "description": "Outpatient consultation", "kind": "consultation", "quantity": 1, "unit_amount": 800.0, "amount": 800.0, "tax": 0.0, "source": "charge:20"},
                                  {"code": "REG", "description": "Registration", "kind": "registration", "quantity": 1, "unit_amount": 200.0, "amount": 200.0, "tax": 0.0, "source": "charge:21"}]},
        }
        self.occupancy = {"wards": {"general-a": {"ward_type": "general", "beds": 20, "occupied": 18, "ratio": 0.9},
                                    "general-b": {"ward_type": "general", "beds": 20, "occupied": 15, "ratio": 0.75},
                                    "icu": {"ward_type": "icu", "beds": 8, "occupied": 7, "ratio": 0.875},
                                    "paeds": {"ward_type": "paediatric", "beds": 10, "occupied": 4, "ratio": 0.4}},
                          "total_beds": 58, "occupied": 44, "ratio": 0.759, "source": "bed-ward-service /v1/occupancy"}
        self.waits = {"date": date.today().isoformat(), "source": "appointment-service /v1/appointments-stats", "departments": {
            "general_medicine": {"booked": 96, "no_show": 14, "cancelled": 6, "no_show_rate": 0.127, "avg_wait_min": 52.0},
            "dermatology": {"booked": 40, "no_show": 9, "cancelled": 2, "no_show_rate": 0.184, "avg_wait_min": 24.5},
            "cardiology": {"booked": 35, "no_show": 3, "cancelled": 1, "no_show_rate": 0.079, "avg_wait_min": 31.0}}}
        self.sent: list[dict] = []
        self.drafts: list[dict] = []
        self.explanations: list[dict] = []
        self.warnings: dict[str, list] = {}
        self.triage_notes: list[dict] = []
        self.calls: list[str] = []

    # ---- scope rule shared with the services ----
    def _scope(self, c: Caller, patient_id: str | None) -> None:
        if c.role == "patient" and patient_id and c.patient_id != patient_id:
            raise AuthForbiddenError("Patients may only access their own records")

    async def call(self, name: str, a: dict[str, Any], c: Caller) -> Any:
        self.calls.append(name)
        return await getattr(self, f"t_{name}")(c, **a)

    # appointment
    async def t_search_slots(self, c, department, date, part_of_day=None):
        out = [s for s in self.slots.values() if s["department"] == department and s["start"].startswith(date)
               and s["slot_id"] not in {a["slot_id"] for a in self.appointments.values() if a["status"] == "booked"}]
        if part_of_day == "morning":
            out = [s for s in out if int(s["start"][11:13]) < 12]
        elif part_of_day == "afternoon":
            out = [s for s in out if int(s["start"][11:13]) >= 12]
        return sorted(out, key=lambda s: s["start"])

    async def t_book_appointment(self, c, slot_id, patient_id, confirmed, channel="agent"):
        if not confirmed:
            raise ValidationError("Patient confirmation required")
        self._scope(c, patient_id)
        if slot_id not in self.slots:
            raise NotFoundError("Slot not found")
        if any(a["slot_id"] == slot_id and a["status"] == "booked" for a in self.appointments.values()):
            raise ConflictError("Slot already booked")
        s = self.slots[slot_id]
        aid = f"A-{len(self.appointments) + 1021:07d}"
        self.appointments[aid] = {"appointment_id": aid, "patient_id": patient_id, "slot_id": slot_id, "slot": s["start"], "doctor_id": s["doctor_id"],
                                  "department": s["department"], "status": "booked", "channel": channel}
        return copy.deepcopy(self.appointments[aid])

    async def t_reschedule(self, c, appointment_id, slot_id, confirmed):
        if not confirmed:
            raise ValidationError("Patient confirmation required")
        a = self.appointments.get(appointment_id) or (_ for _ in ()).throw(NotFoundError("Appointment not found"))
        self._scope(c, a["patient_id"])
        s = self.slots[slot_id]
        a.update(slot_id=slot_id, slot=s["start"], doctor_id=s["doctor_id"], department=s["department"])
        return copy.deepcopy(a)

    async def t_cancel(self, c, appointment_id, confirmed):
        if not confirmed:
            raise ValidationError("Patient confirmation required")
        a = self.appointments.get(appointment_id) or (_ for _ in ()).throw(NotFoundError("Appointment not found"))
        self._scope(c, a["patient_id"])
        a["status"] = "cancelled"
        return copy.deepcopy(a)

    async def t_list_appointments(self, c, patient_id):
        self._scope(c, patient_id)
        return [copy.deepcopy(a) for a in self.appointments.values() if a["patient_id"] == patient_id and a["status"] == "booked"]

    async def t_get_patient_contact(self, c, patient_id):
        self._scope(c, patient_id)
        return {"patient_id": patient_id, "reminder_channel": "sms", "preferred_language": "en"}

    # emr
    async def t_get_vitals(self, c, patient_id):
        self._scope(c, patient_id)
        return {"patient_id": patient_id, "source": f"vitals:{patient_id}", "vitals": self.vitals.get(patient_id)}

    async def t_get_allergies(self, c, patient_id):
        self._scope(c, patient_id)
        return copy.deepcopy(self.allergies.get(patient_id, []))

    async def t_get_encounter(self, c, encounter_id):
        e = self.encounters.get(encounter_id) or (_ for _ in ()).throw(NotFoundError("Encounter not found"))
        self._scope(c, e["patient_id"])
        return copy.deepcopy(e)

    async def t_get_orders(self, c, encounter_id):
        return (await self.t_get_encounter(c, encounter_id))["lab_orders"]

    async def t_get_results(self, c, order_id):
        return await self.t_get_result(c, order_id)

    async def t_create_triage_note(self, c, encounter_id, text):
        self.triage_notes.append({"encounter_id": encounter_id, "text": text})
        return {"note_id": len(self.triage_notes), "version": 1}

    async def t_save_summary_draft(self, c, encounter_id, kind, statements):
        self.drafts.append({"summary_id": len(self.drafts) + 1, "encounter_id": encounter_id, "kind": kind, "statements": statements, "status": "draft"})
        return {"summary_id": len(self.drafts), "status": "draft"}

    async def t_get_prescription(self, c, prescription_id):
        rx = self.prescriptions.get(prescription_id) or (_ for _ in ()).throw(NotFoundError("Prescription not found"))
        return {"prescription_id": prescription_id, **copy.deepcopy(rx)}

    # lab
    async def t_get_result(self, c, order_id):
        r = self.results.get(order_id) or (_ for _ in ()).throw(NotFoundError("Lab order not found"))
        self._scope(c, r["patient_id"])
        return copy.deepcopy(r)

    async def t_get_reference_range(self, c, test_code):
        n, u, lo, hi, clo, chi = RANGES[test_code]
        return {"test_code": test_code, "name": n, "unit": u, "low": lo, "high": hi, "critical_low": clo, "critical_high": chi,
                "source": f"reference_range:{test_code}"}

    async def t_notify_doctor(self, c, alert_id, doctor_id, order_id, test):
        key = f"critical:{alert_id}"
        if not any(s["key"] == key for s in self.sent):
            self.sent.append({"key": key, "to": doctor_id, "template": "critical_lab_value", "order_id": order_id, "test": test})
        return {"notification_id": len(self.sent), "status": "scheduled"}

    async def t_save_explanation_draft(self, c, order_id, text):
        self.explanations.append({"order_id": order_id, "text": text, "status": "draft"})
        return {"explanation_id": len(self.explanations), "status": "draft"}

    # pharmacy
    async def t_check_stock(self, c, drug_code):
        d = DRUGS[drug_code]
        return {"code": drug_code, "stock": d["stock"], "reorder_level": d["reorder_level"], "low": d["stock"] <= d["reorder_level"]}

    async def t_get_drug(self, c, drug_code):
        if drug_code not in DRUGS:
            raise NotFoundError("Unknown drug")
        return copy.deepcopy(DRUGS[drug_code])

    async def t_attach_warnings(self, c, prescription_id, warnings):
        self.warnings[prescription_id] = warnings
        return {"prescription_id": prescription_id, "safety_warnings": warnings}

    # billing
    async def t_get_invoice(self, c, invoice_id):
        inv = self.invoices.get(invoice_id) or (_ for _ in ()).throw(NotFoundError("Invoice not found"))
        self._scope(c, inv["patient_id"])
        return copy.deepcopy(inv)

    async def t_get_charges(self, c, patient_id):
        self._scope(c, patient_id)
        return []

    async def t_precheck_claim(self, c, invoice_id, documents, diagnosis_codes):
        inv = await self.t_get_invoice(c, invoice_id)
        kinds = {ln["kind"] for ln in inv["lines"]}
        req = {"id_proof", "policy_card", "itemised_invoice"} | ({"discharge_summary", "admission_note"} if inv["type"] == "ipd" else set())
        req |= {"lab_reports"} if "lab" in kinds else set()
        req |= {"prescription_copy"} if "pharmacy" in kinds else set()
        f = [{"type": "missing_document", "item": d, "severity": "blocking", "rule": "TARIFF-DOC-01"} for d in sorted(req - set(documents) - {"itemised_invoice"})]
        if not diagnosis_codes:
            f.append({"type": "coding", "item": "diagnosis_code", "severity": "blocking", "rule": "CODING-01", "message": "At least one ICD-10 diagnosis code is required"})
        f += [{"type": "coding", "item": x, "severity": "blocking", "rule": "CODING-02", "message": "Diagnosis code is not in ICD-10 format"}
              for x in diagnosis_codes if not ICD.match(x)]
        return {"claim_id": "CLM-FAKE1", "invoice_id": invoice_id, "ready": not any(x["severity"] == "blocking" for x in f), "findings": f}

    # operations
    async def t_get_occupancy(self, c):
        return copy.deepcopy(self.occupancy)

    async def t_get_waiting_times(self, c, day=None):
        return copy.deepcopy(self.waits)

    async def t_get_stock_alerts(self, c):
        return [{"code": k, "stock": d["stock"], "reorder_level": d["reorder_level"], "source": "pharmacy-service /v1/pharmacy/stock"}
                for k, d in DRUGS.items() if d["stock"] <= d["reorder_level"]]

    async def t_query_metrics(self, c, name, hours=24):
        values = {"sh.lab.critical_alerts": 3, "sh.appointments.noshow": 26, "sh.appointments.booked": 171}
        return {"name": name, "value": values.get(name), "window_hours": hours, "source": f"fake-log-analytics:{name}"}


class FakeToolClient(ToolClient):
    def __init__(self, backend: FakeBackend | None = None):
        self.backend = backend or FakeBackend()

    async def _invoke(self, name: str, args: dict[str, Any], caller: Caller) -> Any:
        return await self.backend.call(name, args, caller)
