"""Patient service (PAT-1, PAT-2): registration with duplicate check and consent, contact
updates (patient-scoped, audited), search, and a minimal internal view for other services."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, EmailStr, Field, field_validator
from shcommon.app_factory import ServiceRuntime
from shcommon.audit import audit
from shcommon.auth import User, ensure_patient_scope, require_role
from shcommon.db import utcnow
from shcommon.errors import ConflictError, NotFoundError
from shcommon.outbox import publish_event
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .models import Consent, Patient

CONSENT_KINDS = ("treatment", "data_processing", "reminders", "ai_assistance")


class ConsentIn(BaseModel):
    kind: str
    granted: bool

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if v not in CONSENT_KINDS:
            raise ValueError(f"kind must be one of {CONSENT_KINDS}")
        return v


class PatientIn(BaseModel):
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    date_of_birth: date
    sex: str = Field(pattern="^(female|male|other)$")
    phone: str = Field(pattern=r"^\+?[0-9]{10,15}$")
    email: EmailStr | None = None
    address: str | None = Field(default=None, max_length=250)
    insurance_id: str | None = Field(default=None, max_length=40)
    preferred_language: str = "en"
    reminder_channel: str = Field(default="sms", pattern="^(sms|email)$")
    consents: list[ConsentIn] = Field(min_length=1)


class ContactUpdate(BaseModel):
    phone: str | None = Field(default=None, pattern=r"^\+?[0-9]{10,15}$")
    email: EmailStr | None = None
    address: str | None = Field(default=None, max_length=250)
    preferred_language: str | None = None
    reminder_channel: str | None = Field(default=None, pattern="^(sms|email)$")


def to_dict(p: Patient, full: bool = True) -> dict:
    d = {"patient_id": p.id, "first_name": p.first_name, "last_name": p.last_name,
         "date_of_birth": p.date_of_birth.isoformat(), "sex": p.sex}
    if full:
        d.update(phone=p.phone, email=p.email, address=p.address, insurance_id=p.insurance_id,
                 preferred_language=p.preferred_language, reminder_channel=p.reminder_channel)
    return d


def _next_id(s: Session) -> str:
    n = s.execute(select(func.count()).select_from(Patient)).scalar_one()
    while True:
        n += 1
        pid = f"P-{n:06d}"
        if not s.get(Patient, pid):
            return pid


def seed(s: Session) -> None:
    """Two synthetic patients so seeded patient logins (P-000001/2) resolve."""
    if s.get(Patient, "P-000001"):
        return
    seeds = (("P-000001", "Asha", "Verma", date(1988, 4, 12), "female", "+919800000001"),
             ("P-000002", "Rohan", "Iyer", date(1975, 9, 3), "male", "+919800000002"))
    for pid, fn, ln, dob, sex, phone in seeds:
        s.add(Patient(id=pid, first_name=fn, last_name=ln, date_of_birth=dob, sex=sex, phone=phone,
                      email=f"{pid.lower()}@example.com", reminder_channel="sms"))
    s.flush()  # parents first: there is no ORM relationship to order the inserts
    for pid, *_ in seeds:
        for k in CONSENT_KINDS:
            s.add(Consent(patient_id=pid, kind=k, granted=True, recorded_by="seed"))


def build_router(rt: ServiceRuntime) -> APIRouter:
    r = APIRouter(prefix="/v1/patients", tags=["patients"])
    db = rt.db

    @r.post("", status_code=201)
    def register(body: PatientIn, user: User = Depends(require_role("receptionist", "administrator")),
                 s: Session = Depends(rt.session())) -> dict:
        dup = s.execute(select(Patient).where(
            func.lower(Patient.first_name) == body.first_name.lower(),
            func.lower(Patient.last_name) == body.last_name.lower(),
            Patient.date_of_birth == body.date_of_birth, Patient.phone == body.phone)).scalar_one_or_none()
        if dup:
            raise ConflictError(f"Possible duplicate of existing patient {dup.id}")
        pid = _next_id(s)
        p = Patient(id=pid, **body.model_dump(exclude={"consents"}))
        s.add(p)
        s.flush()  # patient row before its consents (foreign key)
        for c in body.consents:
            s.add(Consent(patient_id=pid, kind=c.kind, granted=c.granted, recorded_by=user.sub))
        s.flush()
        publish_event(s, db, "PatientRegistered", {"patient_id": pid}, patient_id=pid)
        audit(s, db, user, "write", "patient", pid, patient_id=pid, purpose="registration")
        return {"patient_id": pid}

    @r.get("")
    def search(q: str = Query(min_length=2, max_length=80), dob: date | None = None,
               limit: int = Query(20, le=100), offset: int = 0,
               user: User = Depends(require_role("receptionist", "doctor", "nurse", "administrator")),
               s: Session = Depends(rt.session())) -> dict:
        like = f"%{q.lower()}%"
        stmt = select(Patient).where(or_(func.lower(Patient.first_name).like(like), func.lower(Patient.last_name).like(like),
                                         Patient.phone.like(f"%{q}%"), Patient.id == q))
        if dob:
            stmt = stmt.where(Patient.date_of_birth == dob)
        rows = s.execute(stmt.order_by(Patient.id).offset(offset).limit(limit)).scalars().all()
        audit(s, db, user, "read", "patient_search", None, purpose="search")
        return {"items": [to_dict(p, full=False) for p in rows], "limit": limit, "offset": offset}

    @r.get("/{patient_id}")
    def get_patient(patient_id: str, request: Request,
                    user: User = Depends(require_role("patient", "receptionist", "doctor", "nurse", "administrator",
                                                      "lab_technician", "pharmacist", "billing_officer")),
                    s: Session = Depends(rt.session())) -> dict:
        ensure_patient_scope(user, patient_id, request)
        p = s.get(Patient, patient_id)
        if not p:
            raise NotFoundError("Patient not found")
        audit(s, db, user, "read", "patient", patient_id, patient_id=patient_id)
        # 'R minimal' roles (section 6.2) see identity only, not contact details
        full = user.role in ("patient", "receptionist", "doctor", "nurse", "administrator")
        return to_dict(p, full=full)

    @r.put("/{patient_id}")
    def update_contact(patient_id: str, body: ContactUpdate, request: Request,
                       user: User = Depends(require_role("patient", "receptionist", "administrator")),
                       s: Session = Depends(rt.session())) -> dict:
        ensure_patient_scope(user, patient_id, request)
        p = s.get(Patient, patient_id)
        if not p:
            raise NotFoundError("Patient not found")
        changed = [k for k, v in body.model_dump(exclude_none=True).items() if getattr(p, k) != v]
        for k, v in body.model_dump(exclude_none=True).items():
            setattr(p, k, v)
        p.updated_at = utcnow()
        audit(s, db, user, "write", "patient_contact", patient_id, patient_id=patient_id,
              detail="fields=" + ",".join(changed))
        return to_dict(p)

    @r.post("/{patient_id}/consents", status_code=201)
    def add_consent(patient_id: str, body: ConsentIn, request: Request,
                    user: User = Depends(require_role("patient", "receptionist")), s: Session = Depends(rt.session())) -> dict:
        ensure_patient_scope(user, patient_id, request)
        if not s.get(Patient, patient_id):
            raise NotFoundError("Patient not found")
        s.add(Consent(patient_id=patient_id, kind=body.kind, granted=body.granted, recorded_by=user.sub))
        audit(s, db, user, "write", "consent", patient_id, patient_id=patient_id, detail=body.kind)
        return {"patient_id": patient_id, "kind": body.kind, "granted": body.granted}

    @r.get("/{patient_id}/consents")
    def consents(patient_id: str, request: Request,
                 user: User = Depends(require_role("patient", "receptionist", "doctor", "system")),
                 s: Session = Depends(rt.session())) -> dict:
        ensure_patient_scope(user, patient_id, request)
        latest: dict[str, bool] = {}
        for c in s.execute(select(Consent).where(Consent.patient_id == patient_id).order_by(Consent.id)).scalars():
            latest[c.kind] = c.granted
        return {"patient_id": patient_id, "consents": latest}

    @r.get("/{patient_id}/contact")
    def contact_internal(patient_id: str, user: User = Depends(require_role("system")),
                         s: Session = Depends(rt.session())) -> dict:
        """Internal (service identity only): the Notification service resolves the channel here."""
        p = s.get(Patient, patient_id)
        if not p:
            raise NotFoundError("Patient not found")
        audit(s, db, user, "read", "patient_contact", patient_id, patient_id=patient_id, purpose="notification")
        return {"patient_id": p.id, "channel": p.reminder_channel, "phone": p.phone, "email": p.email,
                "preferred_language": p.preferred_language}

    return r
