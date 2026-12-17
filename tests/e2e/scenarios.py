#!/usr/bin/env python3
"""End-to-end scenarios 1-5 (section 8) through the API gateway.

    python tests/e2e/scenarios.py --gateway http://localhost:8080            # docker compose
    python tests/e2e/scenarios.py --gateway https://<apim>.azure-api.net     # Azure

Prints each step with the correlation id to look up in traces (query 03-follow-business-flow.kql)
and writes tests/reports/e2e-<time>.json. Exit code 0 only if every scenario passed.
Uses the seeded synthetic users (password SEED_USER_PASSWORD, default Synthetic#2026).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

PASSWORD = "Synthetic#2026"


class Step(Exception):
    pass


class Runner:
    def __init__(self, gateway: str, password: str):
        self.c = httpx.Client(base_url=gateway.rstrip("/"), timeout=60)
        self.password = password
        self.tokens: dict[str, dict] = {}
        self.log: list[dict] = []
        self.scenario = ""

    def h(self, user: str) -> dict:
        if user not in self.tokens:
            r = self.c.post("/identity/v1/auth/login", json={"username": user, "password": self.password})
            if r.status_code != 200:
                raise Step(f"login {user} failed: {r.status_code}")
            self.tokens[user] = {"authorization": f"Bearer {r.json()['access_token']}"}
        return self.tokens[user]

    def call(self, user: str, method: str, path: str, expect: tuple[int, ...] = (200, 201), **kw) -> Any:
        cid = f"c-e2e-{uuid.uuid4().hex[:8]}"
        r = self.c.request(method, path, headers={**self.h(user), "x-correlation-id": cid}, **kw)
        self.log.append({"scenario": self.scenario, "user": user, "call": f"{method} {path}", "status": r.status_code, "correlation_id": cid})
        if r.status_code not in expect:
            raise Step(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        print(f"    {r.status_code} {method} {path}  [{cid}]")
        return r.json() if r.content and r.headers.get("content-type", "").startswith("application/json") else r.content

    def wait(self, what: str, fn: Callable[[], Any], timeout: float = 45) -> Any:
        end = time.time() + timeout
        while time.time() < end:
            v = fn()
            if v:
                return v
            time.sleep(1.5)
        raise Step(f"timed out waiting for {what}")

    def free_slot(self, user: str, dept: str, part: str | None = None) -> dict:
        for d in range(0, 8):
            day = date.today() + timedelta(days=d)
            params = {"date": day.isoformat(), "department": dept, **({"part_of_day": part} if part else {})}
            slots = self.call(user, "GET", "/appointment/v1/appointments/slots", params=params)
            if slots:
                return slots[0]
        raise Step(f"no free {dept} slot")

    def wait_charges(self, patient_id: str, kinds: set[str]) -> None:
        """Charges arrive asynchronously from events; invoice only when all expected kinds are in."""
        self.wait(f"charges {sorted(kinds)}", lambda: kinds <= {c["kind"] for c in self.call(
            "billing1", "GET", "/billing/v1/charges", params={"patient_id": patient_id})}, timeout=60)

    def chat(self, user: str, message: str = "", **kw) -> dict:
        return self.call(user, "POST", "/chat/v1/chat", json={"message": message, **kw})

    def approve(self, user: str, action: str) -> dict:
        items = self.wait(f"approval {action}", lambda: [a for a in self.call(user, "GET", "/chat/v1/approvals") if a["action"] == action])
        return self.call(user, "POST", f"/chat/v1/approvals/{items[-1]['approval_id']}/decision", json={"approve": True})

    # ------------------------------------------------------------------ scenarios
    def s1_booking_by_agent(self) -> None:
        r = self.chat("patient1", "I need a skin doctor tomorrow morning")
        res = r["result"]
        if res["status"] != "needs_confirmation":
            raise Step(f"expected a slot proposal, got {res['status']}: {res['message']}")
        print(f"    agent: {res['message'].splitlines()[0]}")
        r2 = self.chat("patient1", "1", conversation_id=r["conversation_id"])
        if "Booked" not in r2["result"]["message"]:
            raise Step(r2["result"]["message"])
        appt = r2["result"]["data"]["appointment"]
        mine = self.call("patient1", "GET", "/appointment/v1/appointments")["items"]
        if not any(a["appointment_id"] == appt["appointment_id"] and a["channel"] == "agent" for a in mine):
            raise Step("booking not visible with channel=agent")
        self.wait("confirmation notification", lambda: [n for n in self.call("reception1", "GET", "/notification/v1/notifications",
                                                                                params={"recipient_id": "P-000001"}) if n["template"] == "appointment_confirmed"])

    def s2_walk_in(self) -> None:
        reg = self.call("reception1", "POST", "/patient/v1/patients", json={
            "first_name": "Walkin", "last_name": f"Case{uuid.uuid4().hex[:5]}", "date_of_birth": "1984-06-01", "sex": "male",
            "phone": "+9199" + str(int(time.time()))[-8:], "consents": [{"kind": "treatment", "granted": True}]})
        pid = reg["patient_id"]
        slot = self.free_slot("reception1", "general_medicine")
        appt = self.call("reception1", "POST", "/appointment/v1/appointments", json={"slot_id": slot["slot_id"], "patient_id": pid, "channel": "reception"})
        self.call("reception1", "POST", f"/appointment/v1/appointments/{appt['appointment_id']}/checkin")
        enc = self.wait("encounter opened by PatientCheckedIn", lambda: self.call("nurse1", "GET", "/emr/v1/encounters", params={"patient_id": pid}))
        eid = enc[0]["encounter_id"]
        self.call("nurse1", "POST", f"/emr/v1/encounters/{eid}/vitals", json={"temp_c": 38.2, "pulse": 96, "resp_rate": 18, "bp_sys": 124, "bp_dia": 80, "spo2": 97})
        tri = self.chat("nurse1", "Fever and cough for three days", context={"patient_id": pid, "encounter_id": eid})["result"]
        if tri["status"] != "ok" or tri["data"].get("red_flags"):
            raise Step(f"triage unexpected: {tri['status']}")
        print(f"    triage: {tri['message'][:100]}")
        self.call("doctor1", "POST", f"/appointment/v1/appointments/{appt['appointment_id']}/start")
        self.call("doctor1", "POST", f"/emr/v1/encounters/{eid}/notes", json={"kind": "complaint", "text": "Fever and cough for 3 days."})
        self.call("doctor1", "POST", f"/emr/v1/encounters/{eid}/diagnoses", json={"code": "J06.9", "description": "Acute upper respiratory infection"})
        order = self.call("doctor1", "POST", f"/emr/v1/encounters/{eid}/orders", json={"tests": ["CBC"]})
        self.wait("lab order received", lambda: [o for o in self.call("labtech1", "GET", "/lab/v1/lab/orders") if o["order_id"] == order["order_id"]])
        self.call("labtech1", "POST", f"/lab/v1/lab/orders/{order['order_id']}/results",
                  json={"results": [{"test_code": "HB", "value": 11.1}, {"test_code": "WBC", "value": 13.2}, {"test_code": "PLT", "value": 250}]})
        rx = self.call("doctor1", "POST", "/emr/v1/prescriptions", json={"encounter_id": eid, "items": [
            {"drug_code": "WARF5", "dose_mg": 5, "frequency": "OD", "days": 5}, {"drug_code": "IBU400", "dose_mg": 400, "frequency": "TDS", "days": 3}]})
        def warnings_ready():
            item = self.call("pharma1", "GET", f"/pharmacy/v1/pharmacy/queue/{rx['prescription_id']}", expect=(200, 404))
            return item if isinstance(item, dict) and item.get("safety_warnings") else None

        q = self.wait("pharmacy safety warnings", warnings_ready, timeout=60)
        types = {w["type"] for w in q["safety_warnings"]}
        if "interaction" not in types:
            raise Step(f"expected interaction warning, got {types}")
        print(f"    pharmacy agent: {[w['message'][:60] for w in q['safety_warnings']]}")
        self.call("pharma1", "POST", f"/pharmacy/v1/pharmacy/queue/{rx['prescription_id']}/verify", json={
            "decision": "override", "reason": "Discussed with doctor: ibuprofen replaced by paracetamol",
            "adjusted_items": [{"drug_code": "WARF5", "dose_mg": 5, "frequency": "OD", "days": 5}, {"drug_code": "PCM500", "dose_mg": 500, "frequency": "TDS", "days": 3}]})
        self.call("pharma1", "POST", "/pharmacy/v1/pharmacy/dispense", json={"prescription_id": rx["prescription_id"]})
        self.call("doctor1", "POST", f"/emr/v1/encounters/{eid}/close", json={"services": ["consultation"]})
        self.wait_charges(pid, {"registration", "consultation", "lab", "pharmacy"})
        inv = self.call("billing1", "POST", "/billing/v1/invoices", json={"patient_id": pid, "type": "opd"})
        if round(sum(ln["amount"] for ln in inv["lines"]), 2) != inv["subtotal"]:
            raise Step("invoice does not reconcile")
        print(f"    invoice {inv['invoice_id']}: {', '.join(sorted({ln['kind'] for ln in inv['lines']}))}; total {inv['total']}")

    def s3_critical_value(self) -> None:
        enc = self.call("doctor2", "POST", "/emr/v1/encounters", json={"patient_id": "P-000002", "department": "cardiology"})
        order = self.call("doctor2", "POST", f"/emr/v1/encounters/{enc['encounter_id']}/orders", json={"tests": ["K"]})
        self.wait("lab order", lambda: [o for o in self.call("labtech1", "GET", "/lab/v1/lab/orders") if o["order_id"] == order["order_id"]])
        t0 = time.time()
        self.call("labtech1", "POST", f"/lab/v1/lab/orders/{order['order_id']}/results", json={"results": [{"test_code": "K", "value": 7.1}]})
        alert = self.wait("critical alert sent to doctor", lambda: [a for a in self.call("doctor2", "GET", "/lab/v1/lab/critical")
                                                                     if a["order_id"] == order["order_id"] and a["status"] == "sent"], timeout=60)
        print(f"    doctor paged in {time.time() - t0:.1f}s (target < 60 s)")
        ack = self.call("doctor2", "POST", f"/lab/v1/lab/critical/{alert[0]['alert_id']}/ack")
        if not ack["within_target"]:
            raise Step("acknowledgement outside target")
        self.approve("doctor2", "release_lab_explanation")
        rel = self.wait("released explanation", lambda: [x for x in self.call("patient2", "GET", "/lab/v1/lab/patients/P-000002/released")
                                                        if x["order_id"] == order["order_id"]])
        print(f"    patient sees: {rel[0]['explanation'].splitlines()[1][:80]}")

    def s4_admission_discharge_billing(self) -> None:
        adm = self.call("nurse1", "POST", "/beds/v1/admissions", json={"patient_id": "P-000001", "ward_id": "general-a"})
        enc = self.wait("inpatient encounter", lambda: [e for e in self.call("doctor1", "GET", "/emr/v1/encounters", params={"patient_id": "P-000001"})
                                                       if e["status"] == "open"])
        eid = enc[0]["encounter_id"]
        self.call("nurse1", "POST", f"/emr/v1/encounters/{eid}/vitals", json={"temp_c": 37.0, "pulse": 78, "spo2": 98, "bp_sys": 118, "bp_dia": 76})
        for kind, text in (("complaint", "Admitted for observation after fainting episode."), ("plan", "Observation, ECG, review in 24 hours."),
                           ("progress", "Stable, no further episodes.")):
            self.call("doctor1", "POST", f"/emr/v1/encounters/{eid}/notes", json={"kind": kind, "text": text})
        wf = self.call("doctor1", "POST", "/chat/v1/workflows/discharge", json={"patient_id": "P-000001", "encounter_id": eid})
        if wf["steps"][0]["result"]["status"] != "needs_approval":
            raise Step("discharge summary was not routed for approval")
        self.approve("doctor1", "approve_summary")
        self.call("doctor1", "POST", f"/emr/v1/encounters/{eid}/close", json={"services": ["inpatient_visit"]})
        self.call("nurse1", "POST", f"/beds/v1/admissions/{adm['admission_id']}/discharge")
        self.wait_charges("P-000001", {"bed", "consultation"})
        inv = self.call("billing1", "POST", "/billing/v1/invoices", json={"patient_id": "P-000001", "type": "ipd", "admission_id": adm["admission_id"]})
        pre = self.chat("billing1", agent="billing_insurance", intent="precheck",
                        context={"invoice_id": inv["invoice_id"], "documents": ["id_proof"], "diagnosis_codes": []})["result"]
        print(f"    claim pre-check: {pre['message'][:120]}")
        if "discharge summary" not in pre["message"]:
            raise Step("pre-check did not list the missing discharge summary")
        exp = self.chat("patient1", "Please explain my bill", agent="billing_insurance", intent="explain", context={"invoice_id": inv["invoice_id"]})["result"]
        if exp["status"] != "ok":
            raise Step(exp["message"])
        print(f"    bill explanation: {exp['message'][:120]}")

    def s5_surge_brief(self) -> None:
        brief = self.call("admin1", "POST", "/chat/v1/workflows/ops-brief")
        if brief["status"] != "ok" or not brief["data"]["figures"]:
            raise Step("operations brief failed")
        print(f"    {brief['message'][:160]}")
        print("    -> now run a drill (tests/drill/) and the load test (tests/load) to complete scenario 5")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gateway", default="http://localhost:8080")
    ap.add_argument("--password", default=PASSWORD)
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args()
    r = Runner(a.gateway, a.password)
    results = []
    for name in [n for n in dir(r) if n.startswith("s") and n[1].isdigit()]:
        if a.only and not any(name.startswith(o) for o in a.only):
            continue
        r.scenario = name
        print(f"\n== {name}")
        t0 = time.time()
        try:
            getattr(r, name)()
            results.append({"scenario": name, "passed": True, "seconds": round(time.time() - t0, 1)})
            print("   PASS")
        except Step as e:
            results.append({"scenario": name, "passed": False, "error": str(e)})
            print(f"   FAIL: {e}")
    out = Path(__file__).resolve().parents[1] / "reports"
    out.mkdir(exist_ok=True)
    path = out / f"e2e-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps({"results": results, "calls": r.log}, indent=2))
    print(f"\nreport: {path}")
    sys.exit(0 if all(x["passed"] for x in results) else 1)


if __name__ == "__main__":
    main()
