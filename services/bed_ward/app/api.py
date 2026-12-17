"""Bed and Ward service (BED-1): admission, transfer, discharge, one patient per bed,
occupancy gauge, and the admission-cancel compensation step of the admission saga."""
from __future__ import annotations

import os
import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from shcommon.app_factory import ServiceRuntime
from shcommon.audit import audit
from shcommon.auth import User, require_role
from shcommon.db import utcnow
from shcommon.errors import ConflictError, NotFoundError
from shcommon.outbox import publish_event
from shcommon.telemetry import M
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from .models import Admission, Bed, Transfer, Ward

CANCEL_WINDOW_MIN = int(os.environ.get("ADMISSION_CANCEL_WINDOW_MIN", "120"))
WARDS = [("general-a", "General Ward A", "general", 20), ("general-b", "General Ward B", "general", 20),
         ("icu", "Intensive Care Unit", "icu", 8), ("paeds", "Paediatric Ward", "paediatric", 10)]


def seed(s: Session) -> None:
    if s.get(Ward, "general-a"):
        return
    for wid, name, wtype, _n in WARDS:
        s.add(Ward(id=wid, name=name, ward_type=wtype))
    s.flush()  # wards before beds (foreign key)
    for wid, _name, _wtype, n in WARDS:
        for i in range(1, n + 1):
            s.add(Bed(id=f"B-{wid}-{i:02d}", ward_id=wid, label=f"{wid.upper()}-{i:02d}", status="available"))


def occupancy(s: Session) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for w in s.execute(select(Ward)).scalars():
        total = s.execute(select(func.count()).select_from(Bed).where(Bed.ward_id == w.id, Bed.status != "maintenance")).scalar_one()
        occ = s.execute(select(func.count()).select_from(Bed).where(Bed.ward_id == w.id, Bed.status == "occupied")).scalar_one()
        out[w.id] = {"ward_type": w.ward_type, "beds": total, "occupied": occ, "ratio": round(occ / total, 3) if total else 0.0}
    return out


def record_gauge(s: Session) -> None:
    gauge = M.beds_occupancy_ratio
    if not hasattr(gauge, "set"):  # older OpenTelemetry API without synchronous gauges
        return
    for wid, o in occupancy(s).items():
        gauge.set(o["ratio"], {"ward": wid})


class AdmitIn(BaseModel):
    patient_id: str
    bed_id: str | None = None
    ward_id: str | None = None  # pick the first free bed in this ward


class TransferIn(BaseModel):
    to_bed_id: str


class BedStatusIn(BaseModel):
    status: str = Field(pattern="^(available|cleaning|maintenance)$")


def adm_dict(a: Admission) -> dict:
    return {"admission_id": a.id, "patient_id": a.patient_id, "bed_id": a.bed_id, "ward_id": a.ward_id, "status": a.status,
            "admitted_at": a.admitted_at.isoformat(), "discharged_at": a.discharged_at.isoformat() if a.discharged_at else None}


def build_router(rt: ServiceRuntime) -> APIRouter:
    r = APIRouter(prefix="/v1", tags=["beds"])
    db = rt.db
    ward_staff = require_role("nurse", "doctor")

    def adm_or_404(s: Session, aid: str) -> Admission:
        a = s.get(Admission, aid)
        if not a:
            raise NotFoundError("Admission not found")
        return a

    def take_bed(s: Session, bed: Bed, admission_id: str) -> None:
        if bed.status != "available":
            raise ConflictError(f"Bed {bed.id} is {bed.status}")
        bed.status, bed.current_admission_id = "occupied", admission_id
        try:
            s.flush()
        except (IntegrityError, StaleDataError) as e:
            s.rollback()
            raise ConflictError("Bed was just taken by another admission") from e

    def release_bed(s: Session, bed_id: str, status: str = "cleaning") -> None:
        bed = s.get(Bed, bed_id)
        if bed:
            bed.status, bed.current_admission_id = status, None

    @r.get("/wards")
    def wards(user: User = Depends(require_role("nurse", "doctor", "receptionist", "administrator", "system")),
              s: Session = Depends(rt.session())) -> list[dict]:
        occ = occupancy(s)
        return [{"ward_id": w.id, "name": w.name, "ward_type": w.ward_type, **occ[w.id]} for w in s.execute(select(Ward)).scalars()]

    @r.get("/beds")
    def beds(ward_id: str | None = None, status: str | None = None,
             user: User = Depends(require_role("nurse", "doctor", "receptionist", "administrator")),
             s: Session = Depends(rt.session())) -> list[dict]:
        q = select(Bed)
        if ward_id:
            q = q.where(Bed.ward_id == ward_id)
        if status:
            q = q.where(Bed.status == status)
        return [{"bed_id": b.id, "ward_id": b.ward_id, "label": b.label, "status": b.status} for b in s.execute(q.order_by(Bed.id)).scalars()]

    @r.put("/beds/{bed_id}")
    def set_bed(bed_id: str, body: BedStatusIn, user: User = Depends(require_role("nurse", "administrator")),
                s: Session = Depends(rt.session())) -> dict:
        b = s.get(Bed, bed_id)
        if not b:
            raise NotFoundError("Bed not found")
        if b.status == "occupied":
            raise ConflictError("Discharge or transfer the patient first")
        b.status = body.status
        record_gauge(s)
        return {"bed_id": b.id, "status": b.status}

    @r.post("/admissions", status_code=201)
    def admit(body: AdmitIn, user: User = Depends(ward_staff), s: Session = Depends(rt.session())) -> dict:
        if s.execute(select(Admission).where(Admission.patient_id == body.patient_id, Admission.status == "admitted")).first():
            raise ConflictError("Patient already has an active admission")
        if body.bed_id:
            bed = s.get(Bed, body.bed_id)
        elif body.ward_id:
            bed = s.execute(select(Bed).where(Bed.ward_id == body.ward_id, Bed.status == "available").order_by(Bed.id).limit(1)).scalar_one_or_none()
        else:
            bed = None
        if not bed:
            raise ConflictError("No available bed")
        a = Admission(id="ADM-" + uuid.uuid4().hex[:8].upper(), patient_id=body.patient_id, bed_id=bed.id, ward_id=bed.ward_id,
                      status="admitted", admitted_by=user.sub)
        s.add(a)
        take_bed(s, bed, a.id)
        ward = s.get(Ward, bed.ward_id)
        publish_event(s, db, "PatientAdmitted", {"admission_id": a.id, "patient_id": a.patient_id, "bed_id": bed.id, "ward": ward.id,
                                                 "ward_type": ward.ward_type, "admitted_at": a.admitted_at.isoformat(timespec="seconds")},
                      patient_id=a.patient_id)
        audit(s, db, user, "write", "admission", a.id, patient_id=a.patient_id)
        record_gauge(s)
        return adm_dict(a)

    @r.get("/admissions/{aid}")
    def get_admission(aid: str, user: User = Depends(require_role("nurse", "doctor", "billing_officer", "system")),
                      s: Session = Depends(rt.session())) -> dict:
        a = adm_or_404(s, aid)
        audit(s, db, user, "read", "admission", aid, patient_id=a.patient_id)
        return adm_dict(a)

    @r.post("/admissions/{aid}/transfer")
    def transfer(aid: str, body: TransferIn, user: User = Depends(ward_staff), s: Session = Depends(rt.session())) -> dict:
        a = adm_or_404(s, aid)
        if a.status != "admitted":
            raise ConflictError("Admission is not active")
        to = s.get(Bed, body.to_bed_id)
        if not to:
            raise NotFoundError("Bed not found")
        old = a.bed_id
        release_bed(s, old)
        s.flush()
        take_bed(s, to, a.id)
        a.bed_id, a.ward_id = to.id, to.ward_id
        s.add(Transfer(admission_id=a.id, from_bed=old, to_bed=to.id, by=user.sub))
        publish_event(s, db, "PatientTransferred", {"admission_id": a.id, "patient_id": a.patient_id, "from_bed": old, "bed_id": to.id,
                                                    "ward": to.ward_id}, patient_id=a.patient_id)
        audit(s, db, user, "write", "admission", a.id, patient_id=a.patient_id, purpose="transfer")
        record_gauge(s)
        return adm_dict(a)

    @r.post("/admissions/{aid}/discharge")
    def discharge(aid: str, user: User = Depends(ward_staff), s: Session = Depends(rt.session())) -> dict:
        a = adm_or_404(s, aid)
        if a.status != "admitted":
            raise ConflictError("Admission is not active")
        a.status, a.discharged_at = "discharged", utcnow()
        release_bed(s, a.bed_id, "cleaning")
        publish_event(s, db, "PatientDischarged", {"admission_id": a.id, "patient_id": a.patient_id, "bed_id": a.bed_id,
                                                   "discharged_at": a.discharged_at.isoformat(timespec="seconds")}, patient_id=a.patient_id)
        audit(s, db, user, "write", "admission", a.id, patient_id=a.patient_id, purpose="discharge")
        record_gauge(s)
        return adm_dict(a)

    @r.post("/admissions/{aid}/cancel")
    def cancel(aid: str, user: User = Depends(ward_staff), s: Session = Depends(rt.session())) -> dict:
        """Compensation for an admission recorded in error: release the bed and tell other services."""
        a = adm_or_404(s, aid)
        if a.status != "admitted":
            raise ConflictError("Only an active admission can be cancelled")
        if (utcnow() - a.admitted_at).total_seconds() > CANCEL_WINDOW_MIN * 60:
            raise ConflictError("Cancel window has passed; discharge instead")
        a.status = "cancelled"
        release_bed(s, a.bed_id, "available")
        publish_event(s, db, "AdmissionCancelled", {"admission_id": a.id, "patient_id": a.patient_id, "bed_id": a.bed_id},
                      patient_id=a.patient_id)
        audit(s, db, user, "write", "admission", a.id, patient_id=a.patient_id, purpose="cancel")
        record_gauge(s)
        return adm_dict(a)

    @r.get("/occupancy")
    def occ(user: User = Depends(require_role("administrator", "nurse", "system")), s: Session = Depends(rt.session())) -> dict:
        wards = occupancy(s)
        beds = sum(w["beds"] for w in wards.values())
        occd = sum(w["occupied"] for w in wards.values())
        return {"wards": wards, "total_beds": beds, "occupied": occd, "ratio": round(occd / beds, 3) if beds else 0.0,
                "source": "bed-ward-service /v1/occupancy"}

    return r
