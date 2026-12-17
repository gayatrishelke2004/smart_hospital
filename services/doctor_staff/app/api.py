"""Doctor and Staff service (DOC-1): departments, doctors, weekly availability and slots."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from shcommon.app_factory import ServiceRuntime
from shcommon.auth import STAFF, User, require_role
from shcommon.errors import ConflictError, NotFoundError, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Department, Doctor, ScheduleRule, Slot

ANY_USER = ("patient", *STAFF, "system")

DEPARTMENTS = [
    ("general_medicine", "General Medicine", "A"), ("dermatology", "Dermatology", "B"),
    ("cardiology", "Cardiology", "C"), ("orthopaedics", "Orthopaedics", "C"),
    ("paediatrics", "Paediatrics", "D"), ("ent", "ENT", "B"), ("emergency", "Emergency", "ER"),
]
# fictional doctors
DOCTORS = [
    ("D-001", "Dr. A. Kulkarni", "general_medicine"), ("D-002", "Dr. S. Menon", "dermatology"),
    ("D-003", "Dr. R. Bhat", "dermatology"), ("D-004", "Dr. P. Das", "cardiology"),
    ("D-005", "Dr. K. Reddy", "orthopaedics"), ("D-006", "Dr. N. Shah", "paediatrics"),
    ("D-007", "Dr. L. George", "ent"), ("D-008", "Dr. V. Rao", "general_medicine"),
]


def slot_id(doctor_id: str, start: datetime) -> str:
    return f"SL-{doctor_id}-{start:%Y%m%d%H%M}"


def generate_slots(s: Session, from_date: date, days: int, doctor_id: str | None = None) -> int:
    rules_q = select(ScheduleRule)
    if doctor_id:
        rules_q = rules_q.where(ScheduleRule.doctor_id == doctor_id)
    rules = s.execute(rules_q).scalars().all()
    docs = {d.id: d for d in s.execute(select(Doctor)).scalars()}
    existing = {sid for (sid,) in s.execute(select(Slot.id).where(Slot.start >= datetime.combine(from_date, time.min)))}
    created = 0
    for offset in range(days):
        day = from_date + timedelta(days=offset)
        for rule in rules:
            if rule.weekday != day.weekday():
                continue
            cur = datetime.combine(day, rule.start_time)
            end = datetime.combine(day, rule.end_time)
            while cur + timedelta(minutes=rule.slot_minutes) <= end:
                sid = slot_id(rule.doctor_id, cur)
                if sid not in existing:
                    s.add(Slot(id=sid, doctor_id=rule.doctor_id, department_id=docs[rule.doctor_id].department_id,
                               start=cur, end=cur + timedelta(minutes=rule.slot_minutes), status="available", booked=False))
                    existing.add(sid)
                    created += 1
                cur += timedelta(minutes=rule.slot_minutes)
    return created


def seed(s: Session) -> None:
    if s.get(Department, "general_medicine"):
        return
    for did, name, block in DEPARTMENTS:
        s.add(Department(id=did, name=name, block=block))
    s.flush()
    for doc_id, name, dept in DOCTORS:
        s.add(Doctor(id=doc_id, display_name=name, department_id=dept, active=True))
    s.flush()  # departments -> doctors -> schedule rules (foreign keys)
    for doc_id, _name, _dept in DOCTORS:
        for wd in range(6):  # Mon-Sat
            s.add(ScheduleRule(doctor_id=doc_id, weekday=wd, start_time=time(9, 0), end_time=time(13, 0), slot_minutes=15))
            s.add(ScheduleRule(doctor_id=doc_id, weekday=wd, start_time=time(14, 0), end_time=time(17, 0), slot_minutes=15))
    s.flush()
    generate_slots(s, date.today(), 14)


def slot_dict(x: Slot) -> dict:
    return {"slot_id": x.id, "doctor_id": x.doctor_id, "department": x.department_id,
            "start": x.start.isoformat(timespec="minutes"), "end": x.end.isoformat(timespec="minutes"),
            "status": x.status}


class RuleIn(BaseModel):
    weekday: int = Field(ge=0, le=6)
    start_time: time
    end_time: time
    slot_minutes: int = Field(15, ge=5, le=120)


class GenerateIn(BaseModel):
    from_date: date
    days: int = Field(14, ge=1, le=60)
    doctor_id: str | None = None


class SlotIn(BaseModel):
    doctor_id: str
    start: datetime
    minutes: int = Field(15, ge=5, le=120)


class BlockIn(BaseModel):
    blocked: bool
    reason: str | None = Field(default=None, max_length=120)


def build_router(rt: ServiceRuntime) -> APIRouter:
    r = APIRouter(prefix="/v1", tags=["doctors"])
    admin = require_role("administrator", "receptionist")

    @r.get("/departments")
    def departments(user: User = Depends(require_role(*ANY_USER)), s: Session = Depends(rt.session())) -> list[dict]:
        return [{"id": d.id, "name": d.name, "block": d.block} for d in s.execute(select(Department)).scalars()]

    @r.get("/doctors")
    def doctors(department: str | None = None, user: User = Depends(require_role(*ANY_USER)),
                s: Session = Depends(rt.session())) -> list[dict]:
        q = select(Doctor).where(Doctor.active.is_(True))
        if department:
            q = q.where(Doctor.department_id == department)
        return [{"doctor_id": d.id, "name": d.display_name, "department": d.department_id} for d in s.execute(q).scalars()]

    @r.get("/doctors/{doctor_id}")
    def doctor(doctor_id: str, user: User = Depends(require_role(*ANY_USER)), s: Session = Depends(rt.session())) -> dict:
        d = s.get(Doctor, doctor_id)
        if not d:
            raise NotFoundError("Doctor not found")
        return {"doctor_id": d.id, "name": d.display_name, "department": d.department_id, "active": d.active}

    @r.post("/doctors/{doctor_id}/schedule", status_code=201)
    def add_rule(doctor_id: str, body: RuleIn, user: User = Depends(require_role("administrator")),
                 s: Session = Depends(rt.session())) -> dict:
        if not s.get(Doctor, doctor_id):
            raise NotFoundError("Doctor not found")
        if body.end_time <= body.start_time:
            raise ValidationError("end_time must be after start_time")
        s.add(ScheduleRule(doctor_id=doctor_id, **body.model_dump()))
        return {"doctor_id": doctor_id, **body.model_dump(mode="json")}

    @r.post("/slots/generate")
    def generate(body: GenerateIn, user: User = Depends(require_role("administrator", "system")),
                 s: Session = Depends(rt.session())) -> dict:
        return {"created": generate_slots(s, body.from_date, body.days, body.doctor_id)}

    @r.post("/slots", status_code=201)
    def create_slot(body: SlotIn, user: User = Depends(admin), s: Session = Depends(rt.session())) -> dict:
        d = s.get(Doctor, body.doctor_id)
        if not d:
            raise NotFoundError("Doctor not found")
        sid = slot_id(d.id, body.start)
        if s.get(Slot, sid):
            raise ConflictError("Slot already exists")
        x = Slot(id=sid, doctor_id=d.id, department_id=d.department_id, start=body.start,
                 end=body.start + timedelta(minutes=body.minutes), status="available", booked=False)
        s.add(x)
        return slot_dict(x)

    @r.put("/slots/{sid}/block")
    def block(sid: str, body: BlockIn, user: User = Depends(admin), s: Session = Depends(rt.session())) -> dict:
        x = s.get(Slot, sid)
        if not x:
            raise NotFoundError("Slot not found")
        x.status = "blocked" if body.blocked else "available"
        return slot_dict(x)

    @r.get("/slots/{sid}")
    def get_slot(sid: str, user: User = Depends(require_role(*ANY_USER)), s: Session = Depends(rt.session())) -> dict:
        x = s.get(Slot, sid)
        if not x:
            raise NotFoundError("Slot not found")
        return slot_dict(x)

    @r.get("/slots")
    def slots(day: date = Query(alias="date"), department: str | None = None, doctor_id: str | None = None,
              user: User = Depends(require_role(*ANY_USER)), s: Session = Depends(rt.session())) -> list[dict]:
        if not department and not doctor_id:
            raise ValidationError("department or doctor_id is required")
        q = select(Slot).where(Slot.start >= datetime.combine(day, time.min),
                               Slot.start < datetime.combine(day + timedelta(days=1), time.min),
                               Slot.status == "available")
        if department:
            q = q.where(Slot.department_id == department)
        if doctor_id:
            q = q.where(Slot.doctor_id == doctor_id)
        return [slot_dict(x) for x in s.execute(q.order_by(Slot.start, Slot.doctor_id)).scalars()]

    @r.get("/doctors/{doctor_id}/slots")
    def doctor_slots(doctor_id: str, day: date = Query(alias="date"), user: User = Depends(require_role(*ANY_USER)),
                     s: Session = Depends(rt.session())) -> list[dict]:
        q = select(Slot).where(Slot.doctor_id == doctor_id, Slot.start >= datetime.combine(day, time.min),
                               Slot.start < datetime.combine(day + timedelta(days=1), time.min))
        return [{**slot_dict(x), "booked": x.booked} for x in s.execute(q.order_by(Slot.start)).scalars()]

    return r


def register_handlers(rt: ServiceRuntime) -> None:
    c = rt.consumer

    def _mark(s: Session, slot: str | None, booked: bool) -> None:
        if slot and (x := s.get(Slot, slot)):
            x.booked = booked

    @c.on("AppointmentBooked", "appointment-events")
    def _booked(s, env):
        _mark(s, env.data["slot_id"], True)

    @c.on("AppointmentCancelled", "appointment-events")
    def _cancelled(s, env):
        _mark(s, env.data["slot_id"], False)

    @c.on("AppointmentRescheduled", "appointment-events")
    def _resched(s, env):
        _mark(s, env.data["old_slot_id"], False)
        _mark(s, env.data["slot_id"], True)
