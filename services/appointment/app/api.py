"""Appointment service (APP-1..3): search free slots, book without double booking,
reschedule, cancel, waiting list, check-in, no-show, and the OPD wait-time metric."""
from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from shcommon.app_factory import ServiceRuntime
from shcommon.audit import audit
from shcommon.auth import User, ensure_patient_scope, require_role
from shcommon.db import utcnow
from shcommon.errors import ConflictError, DependencyUnavailableError, NotFoundError, ValidationError
from shcommon.logging import get_logger, log_event
from shcommon.outbox import publish_event
from shcommon.privacy import patient_ref
from shcommon.resilience import ServiceClient
from shcommon.telemetry import M
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from .models import Appointment, SlotCache, SlotLock, WaitlistEntry

log = get_logger("appointment")
ACTIVE = ("booked", "checked_in", "in_consultation")


class DoctorDirectory:
    """Synchronous questions to the Doctor and Staff service (APIs for questions)."""

    def __init__(self) -> None:
        self.client = ServiceClient("doctor-staff")

    def search(self, department: str | None, day: date, doctor_id: str | None) -> list[dict]:
        params: dict[str, Any] = {"date": day.isoformat()}
        if department:
            params["department"] = department
        if doctor_id:
            params["doctor_id"] = doctor_id
        return self.client.get("/v1/slots", params=params)

    def get_slot(self, slot_id: str) -> dict:
        return self.client.get(f"/v1/slots/{slot_id}")


class BookIn(BaseModel):
    slot_id: str = Field(min_length=5, max_length=40)
    patient_id: str
    channel: str = Field("portal", pattern="^(agent|portal|reception)$")
    waitlist_id: int | None = None


class RescheduleIn(BaseModel):
    slot_id: str = Field(min_length=5, max_length=40)


class WaitlistIn(BaseModel):
    patient_id: str
    department: str
    preferred_date: date


def appt_dict(a: Appointment) -> dict:
    return {"appointment_id": a.id, "patient_id": a.patient_id, "doctor_id": a.doctor_id, "department": a.department,
            "slot_id": a.slot_id, "slot": a.slot_start.isoformat(timespec="minutes"), "status": a.status,
            "channel": a.channel, "checked_in_at": a.checked_in_at.isoformat() if a.checked_in_at else None}


def _next_id(s: Session) -> str:
    # random ids avoid collisions between concurrent bookings of different slots
    return "A-" + uuid.uuid4().hex[:8].upper()


def _event_data(a: Appointment, **extra: Any) -> dict:
    return {"appointment_id": a.id, "patient_id": a.patient_id, "doctor_id": a.doctor_id, "department": a.department,
            "slot_id": a.slot_id, "slot": a.slot_start.isoformat(timespec="minutes"), **extra}


def build_router(rt: ServiceRuntime) -> APIRouter:
    r = APIRouter(prefix="/v1", tags=["appointments"])
    db = rt.db
    if not hasattr(rt, "doctors"):
        rt.doctors = DoctorDirectory()  # type: ignore[attr-defined]

    def resolve_slot(s: Session, slot_id: str) -> dict:
        try:
            slot = rt.doctors.get_slot(slot_id)  # type: ignore[attr-defined]
        except DependencyUnavailableError:
            cached = s.get(SlotCache, slot_id)
            if not cached:
                raise
            log_event(log, "slot.resolved_from_cache", level=30, operation="book")
            return {"slot_id": cached.slot_id, "doctor_id": cached.doctor_id, "department": cached.department,
                    "start": cached.start.isoformat(), "status": "available"}
        if slot.get("status") != "available":
            raise ConflictError("Slot is not available")
        return slot

    def offer_to_waitlist(s: Session, department: str, slot_id: str, slot_start: datetime) -> None:
        """A released slot is offered to the first waiting patient for that department and day."""
        w = s.execute(select(WaitlistEntry).where(WaitlistEntry.department == department, WaitlistEntry.status == "waiting",
                                                  WaitlistEntry.preferred_date == slot_start.date())
                      .order_by(WaitlistEntry.id).limit(1)).scalar_one_or_none()
        if w:
            w.status, w.offered_slot_id = "offered", slot_id
            publish_event(s, db, "WaitlistSlotOffered",
                          {"waitlist_id": w.id, "patient_id": w.patient_id, "slot_id": slot_id,
                           "slot": slot_start.isoformat(timespec="minutes"), "department": department},
                          patient_id=w.patient_id)

    def get_appt(s: Session, appointment_id: str, user: User, request: Request) -> Appointment:
        a = s.get(Appointment, appointment_id)
        if not a:
            raise NotFoundError("Appointment not found")
        ensure_patient_scope(user, a.patient_id, request)
        return a

    @r.get("/appointments/slots")
    def search_slots(day: date = Query(alias="date"), department: str | None = None, doctor_id: str | None = None,
                     part_of_day: str | None = Query(None, pattern="^(morning|afternoon)$"),
                     user: User = Depends(require_role("patient", "receptionist", "doctor", "nurse", "system")),
                     s: Session = Depends(rt.session())) -> list[dict]:
        if not department and not doctor_id:
            raise ValidationError("department or doctor_id is required")
        slots = rt.doctors.search(department, day, doctor_id)  # type: ignore[attr-defined]
        ids = [x["slot_id"] for x in slots]
        locked = {sid for (sid,) in s.execute(select(SlotLock.slot_id).where(SlotLock.slot_id.in_(ids)))}
        cached = {sid for (sid,) in s.execute(select(SlotCache.slot_id).where(SlotCache.slot_id.in_(ids)))}
        now = datetime.now()
        free, to_cache = [], []
        for x in slots:
            start = datetime.fromisoformat(x["start"])
            if x["slot_id"] in locked or start <= now:
                continue
            if part_of_day == "morning" and start.time() >= time(12, 0):
                continue
            if part_of_day == "afternoon" and start.time() < time(12, 0):
                continue
            free.append(x)
            if x["slot_id"] not in cached:
                to_cache.append(SlotCache(slot_id=x["slot_id"], doctor_id=x["doctor_id"], department=x["department"],
                                          start=start, end=datetime.fromisoformat(x["end"])))
        if to_cache:  # best-effort read model: a concurrent search may cache the same rows first
            try:
                with s.begin_nested():
                    s.add_all(to_cache)
            except IntegrityError:
                pass
        return free

    @r.post("/appointments", status_code=201)
    def book(body: BookIn, request: Request, user: User = Depends(require_role("patient", "receptionist", "system")),
             s: Session = Depends(rt.session())) -> dict:
        ensure_patient_scope(user, body.patient_id, request)
        slot = resolve_slot(s, body.slot_id)
        start = datetime.fromisoformat(slot["start"])
        if start <= datetime.now():
            raise ValidationError("Slot is in the past")
        a = Appointment(id=_next_id(s), patient_id=body.patient_id, doctor_id=slot["doctor_id"],
                        department=slot["department"], slot_id=body.slot_id, slot_start=start, status="booked",
                        channel=body.channel)
        try:
            s.add(SlotLock(slot_id=body.slot_id, appointment_id=a.id))
            s.add(a)
            s.flush()
        except IntegrityError as e:
            s.rollback()
            log_event(log, "appointment.conflict", level=30, error_code="DB_CONFLICT", patient_ref=patient_ref(body.patient_id))
            raise ConflictError("Slot already booked") from e
        if body.waitlist_id and (w := s.get(WaitlistEntry, body.waitlist_id)):
            w.status = "booked"
        publish_event(s, db, "AppointmentBooked", _event_data(a, channel=a.channel), patient_id=a.patient_id)
        audit(s, db, user, "write", "appointment", a.id, patient_id=a.patient_id, purpose="booking")
        M.appointments_booked.add(1, {"channel": a.channel, "department": a.department})
        log_event(log, "appointment.booked", patient_ref=patient_ref(a.patient_id), user_role=user.role,
                  department=a.department, channel=a.channel)
        return appt_dict(a)

    @r.get("/appointments")
    def list_appts(request: Request, patient_id: str | None = None, day: date | None = Query(None, alias="date"),
                   doctor_id: str | None = None, limit: int = Query(50, le=200), offset: int = 0,
                   user: User = Depends(require_role("patient", "receptionist", "doctor", "nurse", "billing_officer", "system")),
                   s: Session = Depends(rt.session())) -> dict:
        if user.role == "patient":
            patient_id = user.patient_id
        q = select(Appointment)
        if patient_id:
            q = q.where(Appointment.patient_id == patient_id)
        if doctor_id:
            q = q.where(Appointment.doctor_id == doctor_id)
        if day:
            q = q.where(Appointment.slot_start >= datetime.combine(day, time.min),
                        Appointment.slot_start < datetime.combine(day + timedelta(days=1), time.min))
        rows = s.execute(q.order_by(Appointment.slot_start).offset(offset).limit(limit)).scalars().all()
        return {"items": [appt_dict(a) for a in rows], "limit": limit, "offset": offset}

    @r.get("/appointments/{appointment_id}")
    def get_one(appointment_id: str, request: Request,
                user: User = Depends(require_role("patient", "receptionist", "doctor", "nurse", "system")),
                s: Session = Depends(rt.session())) -> dict:
        return appt_dict(get_appt(s, appointment_id, user, request))

    @r.put("/appointments/{appointment_id}")
    def reschedule(appointment_id: str, body: RescheduleIn, request: Request,
                   user: User = Depends(require_role("patient", "receptionist", "system")),
                   s: Session = Depends(rt.session())) -> dict:
        a = get_appt(s, appointment_id, user, request)
        if a.status != "booked":
            raise ConflictError(f"Cannot reschedule an appointment that is {a.status}")
        slot = resolve_slot(s, body.slot_id)
        old_slot, old_start = a.slot_id, a.slot_start
        try:
            s.execute(SlotLock.__table__.delete().where(SlotLock.slot_id == old_slot))
            s.add(SlotLock(slot_id=body.slot_id, appointment_id=a.id))
            a.slot_id, a.slot_start = body.slot_id, datetime.fromisoformat(slot["start"])
            a.doctor_id, a.department = slot["doctor_id"], slot["department"]
            s.flush()
        except (IntegrityError, StaleDataError) as e:
            s.rollback()
            raise ConflictError("Slot already booked") from e
        publish_event(s, db, "AppointmentRescheduled", _event_data(a, old_slot_id=old_slot,
                                                                   old_slot=old_start.isoformat(timespec="minutes")),
                      patient_id=a.patient_id)
        audit(s, db, user, "write", "appointment", a.id, patient_id=a.patient_id, purpose="reschedule")
        offer_to_waitlist(s, a.department, old_slot, old_start)
        return appt_dict(a)

    @r.post("/appointments/{appointment_id}/cancel")
    def cancel(appointment_id: str, request: Request,
               user: User = Depends(require_role("patient", "receptionist", "system")), s: Session = Depends(rt.session())) -> dict:
        a = get_appt(s, appointment_id, user, request)
        if a.status != "booked":
            raise ConflictError(f"Cannot cancel an appointment that is {a.status}")
        a.status = "cancelled"
        s.execute(SlotLock.__table__.delete().where(SlotLock.slot_id == a.slot_id))
        publish_event(s, db, "AppointmentCancelled", _event_data(a), patient_id=a.patient_id)
        audit(s, db, user, "write", "appointment", a.id, patient_id=a.patient_id, purpose="cancel")
        offer_to_waitlist(s, a.department, a.slot_id, a.slot_start)
        return appt_dict(a)

    @r.post("/appointments/{appointment_id}/checkin")
    def checkin(appointment_id: str, request: Request, user: User = Depends(require_role("receptionist", "nurse")),
                s: Session = Depends(rt.session())) -> dict:
        a = get_appt(s, appointment_id, user, request)
        if a.status != "booked":
            raise ConflictError(f"Cannot check in an appointment that is {a.status}")
        a.status, a.checked_in_at = "checked_in", utcnow()
        publish_event(s, db, "PatientCheckedIn", _event_data(a, time=a.checked_in_at.isoformat(timespec="seconds") + "Z"),
                      patient_id=a.patient_id)
        audit(s, db, user, "write", "appointment", a.id, patient_id=a.patient_id, purpose="checkin")
        return appt_dict(a)

    @r.post("/appointments/{appointment_id}/start")
    def start_consultation(appointment_id: str, request: Request, user: User = Depends(require_role("doctor")),
                           s: Session = Depends(rt.session())) -> dict:
        a = get_appt(s, appointment_id, user, request)
        if a.status != "checked_in":
            raise ConflictError("Patient has not checked in")
        a.status, a.consultation_started_at = "in_consultation", utcnow()
        wait_ms = (a.consultation_started_at - a.checked_in_at).total_seconds() * 1000
        M.opd_wait_ms.record(wait_ms, {"department": a.department})
        return {**appt_dict(a), "wait_ms": round(wait_ms)}

    @r.post("/appointments/{appointment_id}/complete")
    def complete(appointment_id: str, request: Request, user: User = Depends(require_role("doctor")),
                 s: Session = Depends(rt.session())) -> dict:
        a = get_appt(s, appointment_id, user, request)
        if a.status not in ("checked_in", "in_consultation"):
            raise ConflictError(f"Cannot complete an appointment that is {a.status}")
        a.status = "completed"
        return appt_dict(a)

    @r.post("/appointments/{appointment_id}/noshow")
    def noshow(appointment_id: str, request: Request, user: User = Depends(require_role("receptionist", "system")),
               s: Session = Depends(rt.session())) -> dict:
        a = get_appt(s, appointment_id, user, request)
        if a.status != "booked":
            raise ConflictError(f"Cannot mark {a.status} appointment as no-show")
        a.status = "no_show"
        s.execute(SlotLock.__table__.delete().where(SlotLock.slot_id == a.slot_id))
        M.appointments_noshow.add(1, {"department": a.department})
        publish_event(s, db, "AppointmentNoShow", _event_data(a), patient_id=a.patient_id)
        return appt_dict(a)

    @r.post("/waitlist", status_code=201)
    def join_waitlist(body: WaitlistIn, request: Request,
                      user: User = Depends(require_role("patient", "receptionist", "system")), s: Session = Depends(rt.session())) -> dict:
        ensure_patient_scope(user, body.patient_id, request)
        w = WaitlistEntry(patient_id=body.patient_id, department=body.department, preferred_date=body.preferred_date,
                          status="waiting")
        s.add(w)
        s.flush()
        return {"waitlist_id": w.id, "status": w.status}

    @r.get("/waitlist")
    def waitlist(department: str | None = None, user: User = Depends(require_role("receptionist", "administrator")),
                 s: Session = Depends(rt.session())) -> list[dict]:
        q = select(WaitlistEntry).where(WaitlistEntry.status.in_(("waiting", "offered")))
        if department:
            q = q.where(WaitlistEntry.department == department)
        return [{"waitlist_id": w.id, "patient_id": w.patient_id, "department": w.department,
                 "preferred_date": w.preferred_date.isoformat(), "status": w.status, "offered_slot_id": w.offered_slot_id}
                for w in s.execute(q.order_by(WaitlistEntry.id)).scalars()]

    @r.get("/appointments-stats")
    def stats(day: date = Query(alias="date"), user: User = Depends(require_role("administrator", "system")),
              s: Session = Depends(rt.session())) -> dict:
        """Aggregates only (no patient data) for the Operations Agent and dashboards."""
        lo, hi = datetime.combine(day, time.min), datetime.combine(day + timedelta(days=1), time.min)
        rows = s.execute(select(Appointment).where(Appointment.slot_start >= lo, Appointment.slot_start < hi)).scalars().all()
        by_dept: dict[str, dict[str, Any]] = {}
        for a in rows:
            d = by_dept.setdefault(a.department, {"booked": 0, "no_show": 0, "cancelled": 0, "waits_ms": []})
            if a.status == "no_show":
                d["no_show"] += 1
            elif a.status == "cancelled":
                d["cancelled"] += 1
            else:
                d["booked"] += 1
            if a.checked_in_at and a.consultation_started_at:
                d["waits_ms"].append((a.consultation_started_at - a.checked_in_at).total_seconds() * 1000)
        out = {}
        for dept, d in by_dept.items():
            w = sorted(d.pop("waits_ms"))
            total = d["booked"] + d["no_show"]
            out[dept] = {**d, "no_show_rate": round(d["no_show"] / total, 3) if total else 0.0,
                         "avg_wait_min": round(sum(w) / len(w) / 60000, 1) if w else None}
        return {"date": day.isoformat(), "departments": out, "source": "appointment-service /v1/appointments-stats"}

    return r
