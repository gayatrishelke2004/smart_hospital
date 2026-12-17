"""Lab service (LAB-1): orders from EMR events, sample tracking, results against reference
ranges, abnormal/critical flagging, critical-value alert lifecycle, explanation release."""
from __future__ import annotations

import logging
import os
from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from shcommon.app_factory import ServiceRuntime
from shcommon.audit import audit
from shcommon.auth import User, ensure_patient_scope, require_role
from shcommon.db import utcnow
from shcommon.errors import ConflictError, NotFoundError, ValidationError
from shcommon.logging import get_logger, log_event
from shcommon.outbox import publish_event
from shcommon.privacy import patient_ref
from shcommon.telemetry import M
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import CriticalAlert, Explanation, LabOrder, LabResult, ReferenceRange

log = get_logger("lab")
CRITICAL_ACK_TARGET_S = int(os.environ.get("CRITICAL_ACK_TARGET_S", "900"))  # doctor must acknowledge within 15 min

# synthetic reference ranges (adult); not for clinical use
RANGES = [
    ("HB", "Haemoglobin", "g/dL", 12.0, 16.0, 7.0, 20.0, "haematology"),
    ("WBC", "White cell count", "10^9/L", 4.0, 11.0, 2.0, 30.0, "haematology"),
    ("PLT", "Platelets", "10^9/L", 150, 400, 50, 1000, "haematology"),
    ("GLU_F", "Fasting glucose", "mg/dL", 70, 100, 40, 400, "biochemistry"),
    ("NA", "Sodium", "mmol/L", 135, 145, 120, 160, "biochemistry"),
    ("K", "Potassium", "mmol/L", 3.5, 5.1, 2.8, 6.2, "biochemistry"),
    ("CREAT", "Creatinine", "mg/dL", 0.6, 1.2, None, 5.0, "biochemistry"),
    ("TROP", "Troponin I (hs)", "ng/L", 0, 14, None, 100, "cardiac"),
    ("CRP", "C-reactive protein", "mg/L", 0, 5, None, None, "biochemistry"),
]
PANELS = {"CBC": ["HB", "WBC", "PLT"], "BMP": ["NA", "K", "GLU_F", "CREAT"], "GLUCOSE_F": ["GLU_F"]}


def expand(tests: list[str]) -> list[str]:
    out: list[str] = []
    for t in tests:
        for code in PANELS.get(t.upper(), [t.upper()]):
            if code not in out:
                out.append(code)
    return out


def flag_value(rr: ReferenceRange, value: float) -> str:
    if rr.critical_low is not None and value < rr.critical_low:
        return "critical_low"
    if rr.critical_high is not None and value > rr.critical_high:
        return "critical_high"
    if value < rr.low:
        return "low"
    if value > rr.high:
        return "high"
    return "normal"


def seed(s: Session) -> None:
    for code, name, unit, lo, hi, clo, chi, group in RANGES:
        if not s.get(ReferenceRange, code):
            s.add(ReferenceRange(test_code=code, name=name, unit=unit, low=lo, high=hi, critical_low=clo,
                                 critical_high=chi, test_group=group))


class ResultItem(BaseModel):
    test_code: str
    value: float


class ResultsIn(BaseModel):
    results: list[ResultItem] = Field(min_length=1)


class ExplanationIn(BaseModel):
    text: str = Field(min_length=10, max_length=3000)
    created_by: str = "lab-results-agent"


class DecisionIn(BaseModel):
    release: bool
    text: str | None = Field(None, min_length=10, max_length=3000)  # doctor edits


def order_dict(o: LabOrder) -> dict:
    return {"order_id": o.id, "patient_id": o.patient_id, "doctor_id": o.doctor_id, "encounter_id": o.encounter_id,
            "tests": o.tests, "status": o.status, "ordered_at": o.ordered_at.isoformat()}


def results_for(s: Session, order_id: str) -> list[dict]:
    rows = s.execute(select(LabResult).where(LabResult.order_id == order_id).order_by(LabResult.id)).scalars().all()
    out = []
    for r in rows:
        rr = s.get(ReferenceRange, r.test_code)
        out.append({"source": f"lab_result:{r.id}", "test_code": r.test_code, "name": rr.name if rr else r.test_code,
                    "value": r.value, "unit": r.unit, "flag": r.flag,
                    "reference": f"{rr.low}-{rr.high} {rr.unit}" if rr else None})
    return out


def build_router(rt: ServiceRuntime) -> APIRouter:
    r = APIRouter(prefix="/v1/lab", tags=["lab"])
    db = rt.db

    def order_or_404(s: Session, oid: str) -> LabOrder:
        o = s.get(LabOrder, oid)
        if not o:
            raise NotFoundError("Lab order not found")
        return o

    @r.get("/orders")
    def orders(status: str | None = None, user: User = Depends(require_role("lab_technician", "doctor", "system")),
               s: Session = Depends(rt.session())) -> list[dict]:
        q = select(LabOrder).order_by(LabOrder.ordered_at)
        if status:
            q = q.where(LabOrder.status == status)
        return [order_dict(o) for o in s.execute(q.limit(200)).scalars()]

    @r.get("/orders/{oid}")
    def get_order(oid: str, user: User = Depends(require_role("lab_technician", "doctor", "nurse", "system")),
                  s: Session = Depends(rt.session())) -> dict:
        o = order_or_404(s, oid)
        audit(s, db, user, "read", "lab_order", oid, patient_id=o.patient_id)
        return {**order_dict(o), "results": results_for(s, oid)}

    @r.post("/orders/{oid}/collect")
    def collect(oid: str, user: User = Depends(require_role("lab_technician", "nurse")), s: Session = Depends(rt.session())) -> dict:
        o = order_or_404(s, oid)
        if o.status != "ordered":
            raise ConflictError(f"Order is {o.status}")
        o.status, o.collected_at = "collected", utcnow()
        return order_dict(o)

    @r.post("/orders/{oid}/results", status_code=201)
    def enter_results(oid: str, body: ResultsIn, user: User = Depends(require_role("lab_technician")),
                      s: Session = Depends(rt.session())) -> dict:
        o = order_or_404(s, oid)
        if o.status == "resulted":
            raise ConflictError("Results already entered; use an amendment workflow")
        flags, criticals = [], []
        for item in body.results:
            code = item.test_code.upper()
            rr = s.get(ReferenceRange, code)
            if not rr:
                raise ValidationError(f"No reference range for {code}")
            if code not in o.tests:
                raise ValidationError(f"{code} was not ordered")
            flag = flag_value(rr, item.value)
            res = LabResult(order_id=oid, test_code=code, value=item.value, unit=rr.unit, flag=flag, entered_by=user.sub)
            s.add(res)
            s.flush()
            flags.append(flag)
            if flag.startswith("critical"):
                criticals.append((res, rr))
        o.status, o.resulted_at = "resulted", utcnow()
        abnormal = any(f != "normal" for f in flags)
        turnaround = (o.resulted_at - o.ordered_at).total_seconds() * 1000
        group = s.get(ReferenceRange, o.tests[0]).test_group if o.tests and s.get(ReferenceRange, o.tests[0]) else "other"
        M.lab_turnaround_ms.record(turnaround, {"test_group": group})
        publish_event(s, db, "LabResultReady", {"order_id": oid, "result_ref": f"lab_result_set:{oid}", "abnormal": abnormal,
                                                "patient_id": o.patient_id, "doctor_id": o.doctor_id, "tests": o.tests,
                                                "encounter_id": o.encounter_id}, patient_id=o.patient_id)
        for res, rr in criticals:
            alert = CriticalAlert(order_id=oid, patient_id=o.patient_id, doctor_id=o.doctor_id, test_code=res.test_code, status="raised")
            s.add(alert)
            s.flush()
            # carries identifiers and the analyte; the numeric value travels only in the event data, never in telemetry
            publish_event(s, db, "CriticalLabValueDetected", {"alert_id": alert.id, "order_id": oid, "test": res.test_code,
                                                              "value": res.value, "unit": res.unit, "flag": res.flag,
                                                              "patient_id": o.patient_id, "doctor_id": o.doctor_id},
                          patient_id=o.patient_id)
            log_event(log, "lab.critical_detected", level=logging.WARNING, patient_ref=patient_ref(o.patient_id),
                      test_group=rr.test_group)
        audit(s, db, user, "write", "lab_result", oid, patient_id=o.patient_id)
        return {"order_id": oid, "abnormal": abnormal, "critical": len(criticals), "results": results_for(s, oid)}

    @r.get("/reference-ranges/{code}")
    def reference(code: str, user: User = Depends(require_role("lab_technician", "doctor", "nurse", "system")),
                  s: Session = Depends(rt.session())) -> dict:
        rr = s.get(ReferenceRange, code.upper())
        if not rr:
            raise NotFoundError("Unknown test code")
        return {"test_code": rr.test_code, "name": rr.name, "unit": rr.unit, "low": rr.low, "high": rr.high,
                "critical_low": rr.critical_low, "critical_high": rr.critical_high, "source": f"reference_range:{rr.test_code}"}

    # ---- critical value alerts ----
    @r.get("/critical")
    def critical(status: str | None = None, user: User = Depends(require_role("doctor", "system", "administrator")),
                 s: Session = Depends(rt.session())) -> list[dict]:
        q = select(CriticalAlert).order_by(CriticalAlert.raised_at.desc())
        if status:
            q = q.where(CriticalAlert.status == status)
        if user.role == "doctor" and user.staff_id:
            q = q.where(CriticalAlert.doctor_id == user.staff_id)
        return [{"alert_id": a.id, "order_id": a.order_id, "test_code": a.test_code, "doctor_id": a.doctor_id,
                 "status": a.status, "raised_at": a.raised_at.isoformat()} for a in s.execute(q.limit(100)).scalars()]

    @r.post("/critical/{alert_id}/sent")
    def mark_sent(alert_id: int, user: User = Depends(require_role("system")), s: Session = Depends(rt.session())) -> dict:
        """Called by the Lab Results Agent once the doctor has been notified (L3 action)."""
        a = s.get(CriticalAlert, alert_id)
        if not a:
            raise NotFoundError("Alert not found")
        if a.status == "raised":
            a.status, a.sent_at = "sent", utcnow()
            M.lab_critical_alerts.add(1, {"status": "sent"})
        return {"alert_id": a.id, "status": a.status}

    @r.post("/critical/{alert_id}/ack")
    def acknowledge(alert_id: int, user: User = Depends(require_role("doctor")), s: Session = Depends(rt.session())) -> dict:
        a = s.get(CriticalAlert, alert_id)
        if not a:
            raise NotFoundError("Alert not found")
        if a.status == "acknowledged":
            return {"alert_id": a.id, "status": a.status}
        a.acknowledged_at, a.acknowledged_by = utcnow(), user.sub
        within = (a.acknowledged_at - a.raised_at).total_seconds() <= CRITICAL_ACK_TARGET_S
        a.status = "acknowledged"
        M.lab_critical_alerts.add(1, {"status": "acknowledged"})
        publish_event(s, db, "CriticalLabValueAcknowledged", {"alert_id": a.id, "order_id": a.order_id, "within_target": within,
                                                              "ack_seconds": round((a.acknowledged_at - a.raised_at).total_seconds())},
                      patient_id=a.patient_id)
        audit(s, db, user, "write", "critical_alert", str(a.id), patient_id=a.patient_id, purpose="acknowledge")
        return {"alert_id": a.id, "status": a.status, "within_target": within}

    # ---- patient explanations (L2) ----
    @r.post("/orders/{oid}/explanations", status_code=201)
    def draft_explanation(oid: str, body: ExplanationIn, user: User = Depends(require_role("system", "doctor")),
                          s: Session = Depends(rt.session())) -> dict:
        o = order_or_404(s, oid)
        e = Explanation(order_id=oid, patient_id=o.patient_id, text=body.text, status="draft", created_by=body.created_by)
        s.add(e)
        s.flush()
        return {"explanation_id": e.id, "status": "draft"}

    @r.post("/explanations/{eid}/decision")
    def decide(eid: int, body: DecisionIn, user: User = Depends(require_role("doctor")), s: Session = Depends(rt.session())) -> dict:
        e = s.get(Explanation, eid)
        if not e:
            raise NotFoundError("Explanation not found")
        if e.status != "draft":
            raise ConflictError(f"Explanation already {e.status}")
        if body.text:
            e.text = body.text
        e.status = "released" if body.release else "rejected"
        e.released_by, e.released_at = user.sub, utcnow()
        audit(s, db, user, "approve" if body.release else "deny", "lab_explanation", str(eid), patient_id=e.patient_id)
        return {"explanation_id": e.id, "status": e.status}

    @r.get("/patients/{pid}/released")
    def released(pid: str, request: Request, user: User = Depends(require_role("patient", "doctor")),
                 s: Session = Depends(rt.session())) -> list[dict]:
        """Patients see results only after a doctor released an explanation for the order."""
        ensure_patient_scope(user, pid, request)
        out = []
        for e in s.execute(select(Explanation).where(Explanation.patient_id == pid, Explanation.status == "released")).scalars():
            out.append({"order_id": e.order_id, "explanation": e.text, "ai_generated": True, "results": results_for(s, e.order_id)})
        audit(s, db, user, "read", "lab_result_released", None, patient_id=pid)
        return out

    return r


def check_late_alerts(rt: ServiceRuntime) -> int:
    """Marks critical alerts not acknowledged within target as late (Sev 1 alert source)."""
    cutoff = utcnow() - timedelta(seconds=CRITICAL_ACK_TARGET_S)
    n = 0
    with rt.db.session() as s:
        for a in s.execute(select(CriticalAlert).where(CriticalAlert.status.in_(("raised", "sent")),
                                                       CriticalAlert.raised_at < cutoff)).scalars():
            a.status = "late"
            M.lab_critical_alerts.add(1, {"status": "late"})
            log_event(log, "critical_alert.late", level=logging.ERROR, patient_ref=patient_ref(a.patient_id),
                      error_code="CRITICAL_ACK_LATE", resource_id=str(a.id))
            n += 1
    return n


def register_loops(rt: ServiceRuntime) -> None:
    rt.add_loop("critical-late-check", lambda: check_late_alerts(rt), 30.0)


def register_handlers(rt: ServiceRuntime) -> None:
    @rt.consumer.on("LabOrdered", "emr-events")
    def _ordered(s: Session, env):
        d = env.data
        if s.get(LabOrder, d["order_id"]):
            return
        s.add(LabOrder(id=d["order_id"], encounter_id=d.get("encounter_id"), patient_id=d["patient_id"],
                       doctor_id=d.get("doctor_id"), tests=expand(d["tests"]), status="ordered"))
