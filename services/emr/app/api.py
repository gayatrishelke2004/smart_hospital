"""Clinical Records (EMR) service (EMR-1, EMR-2): encounters, vitals, notes with amendment
history, diagnoses, allergies, lab orders, prescriptions and AI summary drafts (approval)."""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from shcommon.app_factory import ServiceRuntime
from shcommon.audit import audit
from shcommon.auth import User, ensure_patient_scope, require_role
from shcommon.db import utcnow
from shcommon.errors import AuthForbiddenError, ConflictError, NotFoundError
from shcommon.outbox import publish_event
from shcommon.telemetry import M
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Allergy, Diagnosis, Encounter, LabOrder, Note, NoteVersion, PatientChart, Prescription, SummaryDraft, Vitals

CLINICAL = ("doctor", "nurse")


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"


class EncounterIn(BaseModel):
    patient_id: str
    appointment_id: str | None = None
    department: str | None = None


class VitalsIn(BaseModel):
    temp_c: float | None = Field(None, ge=30, le=45)
    pulse: int | None = Field(None, ge=20, le=250)
    resp_rate: int | None = Field(None, ge=4, le=80)
    bp_sys: int | None = Field(None, ge=50, le=260)
    bp_dia: int | None = Field(None, ge=30, le=160)
    spo2: int | None = Field(None, ge=50, le=100)


class NoteIn(BaseModel):
    kind: str = Field(pattern="^(complaint|findings|plan|triage|progress)$")
    text: str = Field(min_length=1, max_length=5000)


class AmendIn(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    reason: str = Field(min_length=3, max_length=200)


class DiagnosisIn(BaseModel):
    code: str = Field(pattern=r"^[A-Z][0-9]{2}(\.[0-9A-Z]{1,4})?$")
    description: str = Field(min_length=2, max_length=200)


class AllergyIn(BaseModel):
    substance: str = Field(min_length=2, max_length=80)
    reaction: str | None = Field(None, max_length=120)
    severity: str = Field("moderate", pattern="^(mild|moderate|severe)$")


class OrderIn(BaseModel):
    tests: list[str] = Field(min_length=1, max_length=20)


class RxItem(BaseModel):
    drug_code: str = Field(min_length=2, max_length=20)
    dose_mg: float = Field(gt=0, le=5000)
    frequency: str = Field(pattern="^(OD|BD|TDS|QID|HS|SOS|STAT)$")
    days: int = Field(ge=1, le=90)


class PrescriptionIn(BaseModel):
    encounter_id: str
    items: list[RxItem] = Field(min_length=1, max_length=15)


class CloseIn(BaseModel):
    services: list[str] = Field(default_factory=lambda: ["consultation"])


class SummaryIn(BaseModel):
    kind: str = Field(pattern="^(encounter|discharge)$")
    statements: list[dict[str, str]] = Field(min_length=1)  # [{"text":..., "source":...}]
    created_by: str = "clinical-documentation-agent"


class ApproveIn(BaseModel):
    statements: list[dict[str, str]] | None = None  # doctor edits (optional)
    approve: bool = True


def build_router(rt: ServiceRuntime) -> APIRouter:
    r = APIRouter(prefix="/v1", tags=["emr"])
    db = rt.db

    def enc_or_404(s: Session, eid: str) -> Encounter:
        e = s.get(Encounter, eid)
        if not e:
            raise NotFoundError("Encounter not found")
        return e

    def ensure_open(e: Encounter) -> None:
        if e.status != "open":
            raise ConflictError("Encounter is closed")

    @r.post("/encounters", status_code=201)
    def open_encounter(body: EncounterIn, user: User = Depends(require_role(*CLINICAL)),
                       s: Session = Depends(rt.session())) -> dict:
        e = Encounter(id=_id("E"), patient_id=body.patient_id, appointment_id=body.appointment_id,
                      department=body.department, doctor_id=user.staff_id if user.role == "doctor" else None, status="open")
        s.add(e)
        audit(s, db, user, "write", "encounter", e.id, patient_id=e.patient_id)
        return {"encounter_id": e.id, "status": e.status}

    @r.get("/encounters")
    def list_encounters(patient_id: str, user: User = Depends(require_role(*CLINICAL, "system")),
                        s: Session = Depends(rt.session())) -> list[dict]:
        rows = s.execute(select(Encounter).where(Encounter.patient_id == patient_id).order_by(Encounter.opened_at.desc())).scalars()
        audit(s, db, user, "read", "encounter_list", None, patient_id=patient_id)
        return [{"encounter_id": e.id, "status": e.status, "department": e.department, "appointment_id": e.appointment_id,
                 "opened_at": e.opened_at.isoformat()} for e in rows]

    def record(s: Session, e: Encounter) -> dict[str, Any]:
        """Full record with a source reference for every item (used for grounded summaries)."""
        vit = s.execute(select(Vitals).where(Vitals.encounter_id == e.id).order_by(Vitals.id)).scalars().all()
        notes = []
        for n in s.execute(select(Note).where(Note.encounter_id == e.id).order_by(Note.id)).scalars():
            v = s.execute(select(NoteVersion).where(NoteVersion.note_id == n.id, NoteVersion.version == n.current_version)).scalar_one()
            notes.append({"source": f"note:{n.id}:v{n.current_version}", "kind": n.kind, "text": v.text})
        dx = [{"source": f"diagnosis:{d.id}", "code": d.code, "description": d.description}
              for d in s.execute(select(Diagnosis).where(Diagnosis.encounter_id == e.id)).scalars()]
        orders = [{"source": f"lab_order:{o.id}", "order_id": o.id, "tests": o.tests, "status": o.status,
                   "result_ref": o.result_ref, "abnormal": bool(o.abnormal)}
                  for o in s.execute(select(LabOrder).where(LabOrder.encounter_id == e.id)).scalars()]
        rx = [{"source": f"prescription:{p.id}", "prescription_id": p.id, "items": p.items, "status": p.status}
              for p in s.execute(select(Prescription).where(Prescription.encounter_id == e.id)).scalars()]
        allergies = [{"source": f"allergy:{a.id}", "substance": a.substance, "severity": a.severity, "reaction": a.reaction}
                     for a in s.execute(select(Allergy).where(Allergy.patient_id == e.patient_id)).scalars()]
        return {
            "encounter_id": e.id, "patient_id": e.patient_id, "status": e.status, "department": e.department,
            "admission_id": e.admission_id, "opened_at": e.opened_at.isoformat(),
            "allergies": allergies,  # shown prominently (EMR-1)
            "vitals": [{"source": f"vitals:{v.id}", "temp_c": v.temp_c, "pulse": v.pulse, "resp_rate": v.resp_rate,
                        "bp": f"{v.bp_sys}/{v.bp_dia}" if v.bp_sys else None, "spo2": v.spo2,
                        "recorded_at": v.recorded_at.isoformat()} for v in vit],
            "notes": notes, "diagnoses": dx, "lab_orders": orders, "prescriptions": rx,
        }

    @r.get("/encounters/{eid}")
    def get_encounter(eid: str, user: User = Depends(require_role(*CLINICAL, "system")), s: Session = Depends(rt.session())) -> dict:
        e = enc_or_404(s, eid)
        audit(s, db, user, "read", "encounter", eid, patient_id=e.patient_id)
        return record(s, e)

    @r.post("/encounters/{eid}/vitals", status_code=201)
    def add_vitals(eid: str, body: VitalsIn, user: User = Depends(require_role(*CLINICAL)), s: Session = Depends(rt.session())) -> dict:
        e = enc_or_404(s, eid)
        ensure_open(e)
        v = Vitals(encounter_id=eid, recorded_by=user.sub, **body.model_dump())
        s.add(v)
        s.flush()
        audit(s, db, user, "write", "vitals", str(v.id), patient_id=e.patient_id)
        return {"vitals_id": v.id}

    @r.get("/patients/{pid}/vitals/latest")
    def latest_vitals(pid: str, user: User = Depends(require_role(*CLINICAL, "system")), s: Session = Depends(rt.session())) -> dict:
        v = s.execute(select(Vitals).join(Encounter, Encounter.id == Vitals.encounter_id)
                      .where(Encounter.patient_id == pid).order_by(Vitals.id.desc()).limit(1)).scalar_one_or_none()
        audit(s, db, user, "read", "vitals", None, patient_id=pid)
        if not v:
            return {"patient_id": pid, "vitals": None}
        return {"patient_id": pid, "source": f"vitals:{v.id}", "vitals": {
            "temp_c": v.temp_c, "pulse": v.pulse, "resp_rate": v.resp_rate, "bp_sys": v.bp_sys, "bp_dia": v.bp_dia, "spo2": v.spo2}}

    @r.post("/encounters/{eid}/notes", status_code=201)
    def add_note(eid: str, body: NoteIn, user: User = Depends(require_role(*CLINICAL, "system")),
                 s: Session = Depends(rt.session())) -> dict:
        e = enc_or_404(s, eid)
        ensure_open(e)
        if user.role in ("nurse", "system") and body.kind not in ("triage", "progress"):
            raise AuthForbiddenError("Only doctors may record this note type")
        n = Note(encounter_id=eid, kind=body.kind, current_version=1, author=user.sub)
        s.add(n)
        s.flush()
        s.add(NoteVersion(note_id=n.id, version=1, text=body.text, author=user.sub))
        audit(s, db, user, "write", "note", str(n.id), patient_id=e.patient_id)
        return {"note_id": n.id, "version": 1}

    @r.put("/notes/{note_id}")
    def amend_note(note_id: int, body: AmendIn, user: User = Depends(require_role("doctor")), s: Session = Depends(rt.session())) -> dict:
        n = s.get(Note, note_id)
        if not n:
            raise NotFoundError("Note not found")
        n.current_version += 1
        s.add(NoteVersion(note_id=n.id, version=n.current_version, text=body.text, reason=body.reason, author=user.sub))
        e = s.get(Encounter, n.encounter_id)
        audit(s, db, user, "write", "note_amendment", str(n.id), patient_id=e.patient_id if e else None, detail=body.reason)
        return {"note_id": n.id, "version": n.current_version}

    @r.get("/notes/{note_id}/history")
    def note_history(note_id: int, user: User = Depends(require_role("doctor")), s: Session = Depends(rt.session())) -> list[dict]:
        rows = s.execute(select(NoteVersion).where(NoteVersion.note_id == note_id).order_by(NoteVersion.version)).scalars().all()
        if not rows:
            raise NotFoundError("Note not found")
        audit(s, db, user, "read", "note_history", str(note_id))
        return [{"version": v.version, "text": v.text, "reason": v.reason, "author": v.author,
                 "created_at": v.created_at.isoformat()} for v in rows]

    @r.post("/encounters/{eid}/diagnoses", status_code=201)
    def add_dx(eid: str, body: DiagnosisIn, user: User = Depends(require_role("doctor")), s: Session = Depends(rt.session())) -> dict:
        e = enc_or_404(s, eid)
        ensure_open(e)
        d = Diagnosis(encounter_id=eid, code=body.code, description=body.description, author=user.sub)
        s.add(d)
        s.flush()
        audit(s, db, user, "write", "diagnosis", str(d.id), patient_id=e.patient_id)
        return {"diagnosis_id": d.id}

    @r.post("/patients/{pid}/allergies", status_code=201)
    def add_allergy(pid: str, body: AllergyIn, user: User = Depends(require_role(*CLINICAL)), s: Session = Depends(rt.session())) -> dict:
        a = Allergy(patient_id=pid, recorded_by=user.sub, **body.model_dump())
        s.add(a)
        s.flush()
        audit(s, db, user, "write", "allergy", str(a.id), patient_id=pid)
        return {"allergy_id": a.id}

    @r.get("/patients/{pid}/allergies")
    def allergies(pid: str, user: User = Depends(require_role(*CLINICAL, "pharmacist", "system")),
                  s: Session = Depends(rt.session())) -> list[dict]:
        audit(s, db, user, "read", "allergy", None, patient_id=pid)
        return [{"source": f"allergy:{a.id}", "substance": a.substance, "reaction": a.reaction, "severity": a.severity}
                for a in s.execute(select(Allergy).where(Allergy.patient_id == pid)).scalars()]

    @r.post("/encounters/{eid}/orders", status_code=201)
    def order_tests(eid: str, body: OrderIn, user: User = Depends(require_role("doctor")), s: Session = Depends(rt.session())) -> dict:
        e = enc_or_404(s, eid)
        ensure_open(e)
        o = LabOrder(id=_id("LO"), encounter_id=eid, patient_id=e.patient_id, doctor_id=user.staff_id,
                     tests=[t.upper() for t in body.tests], status="ordered")
        s.add(o)
        publish_event(s, db, "LabOrdered", {"order_id": o.id, "encounter_id": eid, "patient_id": e.patient_id,
                                            "doctor_id": user.staff_id, "tests": o.tests}, patient_id=e.patient_id)
        audit(s, db, user, "write", "lab_order", o.id, patient_id=e.patient_id)
        return {"order_id": o.id, "tests": o.tests}

    @r.post("/prescriptions", status_code=201)
    def prescribe(body: PrescriptionIn, user: User = Depends(require_role("doctor")), s: Session = Depends(rt.session())) -> dict:
        e = enc_or_404(s, body.encounter_id)
        ensure_open(e)
        p = Prescription(id=_id("RX"), encounter_id=e.id, patient_id=e.patient_id, prescriber=user.staff_id or user.sub,
                         items=[i.model_dump() for i in body.items], status="issued")
        s.add(p)
        publish_event(s, db, "PrescriptionIssued", {"prescription_id": p.id, "encounter_id": e.id, "patient_id": e.patient_id,
                                                    "prescriber": p.prescriber, "items": p.items}, patient_id=e.patient_id)
        M.prescriptions_issued.add(1)
        audit(s, db, user, "write", "prescription", p.id, patient_id=e.patient_id)
        return {"prescription_id": p.id, "status": p.status}

    @r.get("/prescriptions/{rx_id}")
    def get_rx(rx_id: str, user: User = Depends(require_role("doctor", "pharmacist", "system")), s: Session = Depends(rt.session())) -> dict:
        p = s.get(Prescription, rx_id)
        if not p:
            raise NotFoundError("Prescription not found")
        audit(s, db, user, "read", "prescription", rx_id, patient_id=p.patient_id)
        return {"prescription_id": p.id, "patient_id": p.patient_id, "encounter_id": p.encounter_id, "items": p.items,
                "status": p.status, "prescriber": p.prescriber}

    @r.post("/encounters/{eid}/close")
    def close(eid: str, body: CloseIn, user: User = Depends(require_role("doctor")), s: Session = Depends(rt.session())) -> dict:
        e = enc_or_404(s, eid)
        ensure_open(e)
        e.status, e.closed_at = "closed", utcnow()
        publish_event(s, db, "EncounterClosed", {"encounter_id": eid, "patient_id": e.patient_id, "department": e.department,
                                                 "admission_id": e.admission_id, "services": body.services}, patient_id=e.patient_id)
        audit(s, db, user, "write", "encounter", eid, patient_id=e.patient_id, purpose="close")
        return {"encounter_id": eid, "status": "closed"}

    # ---- AI summary drafts (L2: doctor approves) ----
    @r.post("/encounters/{eid}/summaries", status_code=201)
    def save_draft(eid: str, body: SummaryIn, user: User = Depends(require_role("doctor", "system")),
                   s: Session = Depends(rt.session())) -> dict:
        e = enc_or_404(s, eid)
        d = SummaryDraft(encounter_id=eid, patient_id=e.patient_id, kind=body.kind, status="draft", created_by=body.created_by,
                         content={"statements": body.statements, "ai_generated": True})
        s.add(d)
        s.flush()
        audit(s, db, user, "write", "summary_draft", str(d.id), patient_id=e.patient_id, purpose="ai_draft")
        return {"summary_id": d.id, "status": "draft"}

    @r.get("/summaries/{sid}")
    def get_summary(sid: int, user: User = Depends(require_role("doctor", "system")), s: Session = Depends(rt.session())) -> dict:
        d = s.get(SummaryDraft, sid)
        if not d:
            raise NotFoundError("Summary not found")
        audit(s, db, user, "read", "summary", str(sid), patient_id=d.patient_id)
        return {"summary_id": d.id, "encounter_id": d.encounter_id, "kind": d.kind, "status": d.status, "content": d.content,
                "approved_by": d.approved_by}

    @r.post("/summaries/{sid}/decision")
    def decide_summary(sid: int, body: ApproveIn, user: User = Depends(require_role("doctor")), s: Session = Depends(rt.session())) -> dict:
        d = s.get(SummaryDraft, sid)
        if not d:
            raise NotFoundError("Summary not found")
        if d.status != "draft":
            raise ConflictError(f"Summary already {d.status}")
        if body.statements is not None:
            d.content = {"statements": body.statements, "ai_generated": True, "edited_by_clinician": True}
        d.status = "approved" if body.approve else "rejected"
        d.approved_by, d.approved_at = user.sub, utcnow()
        audit(s, db, user, "approve" if body.approve else "deny", "summary", str(sid), patient_id=d.patient_id)
        return {"summary_id": d.id, "status": d.status}

    @r.get("/patients/{pid}/summaries")
    def patient_summaries(pid: str, request: Request, user: User = Depends(require_role("patient", "doctor", "nurse")),
                          s: Session = Depends(rt.session())) -> list[dict]:
        ensure_patient_scope(user, pid, request)
        q = select(SummaryDraft).where(SummaryDraft.patient_id == pid)
        if user.role == "patient":
            q = q.where(SummaryDraft.status == "approved")  # patients see approved summaries only
        audit(s, db, user, "read", "summary", None, patient_id=pid)
        return [{"summary_id": d.id, "kind": d.kind, "status": d.status, "content": d.content} for d in s.execute(q).scalars()]

    return r


def register_handlers(rt: ServiceRuntime) -> None:
    c = rt.consumer

    @c.on("PatientRegistered", "patient-events")
    def _registered(s: Session, env):
        pid = env.data["patient_id"]
        if not s.get(PatientChart, pid):
            s.add(PatientChart(patient_id=pid))

    @c.on("PatientCheckedIn", "appointment-events")
    def _checked_in(s: Session, env):
        d = env.data
        if s.execute(select(Encounter).where(Encounter.appointment_id == d["appointment_id"])).first():
            return
        s.add(Encounter(id=_id("E"), patient_id=d["patient_id"], appointment_id=d["appointment_id"],
                        doctor_id=d.get("doctor_id"), department=d.get("department"), status="open"))

    @c.on("LabResultReady", "lab-events")
    def _result(s: Session, env):
        o = s.get(LabOrder, env.data["order_id"])
        if o:
            o.status, o.result_ref, o.abnormal = "resulted", env.data.get("result_ref"), int(bool(env.data.get("abnormal")))

    @c.on("MedicationDispensed", "pharmacy-events")
    def _dispensed(s: Session, env):
        p = s.get(Prescription, env.data["prescription_id"])
        if p:
            p.status = "dispensed"

    @c.on("PatientAdmitted", "bed-events")
    def _admitted(s: Session, env):
        pid = env.data["patient_id"]
        chart = s.get(PatientChart, pid) or PatientChart(patient_id=pid)
        chart.current_admission_id = env.data["admission_id"]
        s.merge(chart)
        s.add(Encounter(id=_id("E"), patient_id=pid, admission_id=env.data["admission_id"], department=env.data.get("ward"),
                        status="open"))

    @c.on("PatientDischarged", "bed-events")
    def _discharged(s: Session, env):
        chart = s.get(PatientChart, env.data["patient_id"])
        if chart:
            chart.current_admission_id = None
