"""Identity and Access service: sign-in, token issue, roles, access audit (IAM-1)."""
from __future__ import annotations

import logging
import os
import uuid
from datetime import timedelta

import bcrypt
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from shcommon.app_factory import ServiceRuntime
from shcommon.audit import audit
from shcommon.auth import ROLES, User, authenticate, issue_token, require_role
from shcommon.config import get_settings
from shcommon.db import utcnow
from shcommon.errors import AuthInvalidError, ConflictError, ValidationError
from shcommon.logging import get_logger, log_event
from shcommon.telemetry import M
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Role, UserAccount

log = get_logger("identity")
MAX_FAILED = 5
LOCK_MINUTES = 15

ROLE_DESCRIPTIONS = {
    "patient": "Patient: own records, appointments, released results and bills",
    "receptionist": "Registration, check-in, schedules",
    "doctor": "Clinical records, orders, prescriptions, approvals",
    "nurse": "Vitals, triage, wards and beds",
    "lab_technician": "Lab orders and results",
    "pharmacist": "Prescription verification and dispensing",
    "billing_officer": "Invoices, payments, claims",
    "administrator": "Operations, configuration, aggregates",
    "sre": "Platform telemetry without patient content",
    "system": "Internal service-to-service identity",
}


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=10)).decode()


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode(), hashed.encode())
    except ValueError:
        return False


class LoginRequest(BaseModel):
    username: str = Field(min_length=3, max_length=80)
    password: str = Field(min_length=6, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    role: str


class CreateUser(BaseModel):
    username: str = Field(min_length=3, max_length=80)
    password: str = Field(min_length=8, max_length=128)
    role: str
    patient_id: str | None = None
    staff_id: str | None = None


# synthetic users for every persona (Phase 4 step 2)
SEED_USERS = [
    ("patient1", "patient", "P-000001", None),
    ("patient2", "patient", "P-000002", None),
    ("reception1", "receptionist", None, "S-REC-1"),
    ("doctor1", "doctor", None, "D-001"),
    ("doctor2", "doctor", None, "D-002"),
    ("nurse1", "nurse", None, "S-NUR-1"),
    ("labtech1", "lab_technician", None, "S-LAB-1"),
    ("pharma1", "pharmacist", None, "S-PHA-1"),
    ("billing1", "billing_officer", None, "S-BIL-1"),
    ("admin1", "administrator", None, "S-ADM-1"),
    ("sre1", "sre", None, "S-SRE-1"),
]


def seed(session: Session) -> None:
    for name, desc in ROLE_DESCRIPTIONS.items():
        if not session.get(Role, name):
            session.add(Role(name=name, description=desc))
    pw = os.environ.get("SEED_USER_PASSWORD", "Synthetic#2026")
    existing = {u for (u,) in session.execute(select(UserAccount.username))}
    hashed = None
    for username, role, pid, sid in SEED_USERS:
        if username in existing:
            continue
        hashed = hashed or hash_password(pw)
        session.add(UserAccount(id="U-" + uuid.uuid4().hex[:8], username=username, password_hash=hashed,
                                role=role, patient_id=pid, staff_id=sid, active=True, failed_attempts=0))


def build_router(rt: ServiceRuntime) -> APIRouter:
    r = APIRouter(prefix="/v1", tags=["identity"])
    db = rt.db

    @r.post("/auth/login", response_model=TokenResponse)
    def login(body: LoginRequest, request: Request, s: Session = Depends(rt.session())):
        acct = s.execute(select(UserAccount).where(UserAccount.username == body.username)).scalar_one_or_none()
        now = utcnow()
        if acct and acct.locked_until and acct.locked_until > now:
            M.auth_failures.add(1, {"reason": "locked", "service": rt.name})
            audit(s, db, User(sub=acct.id, role=acct.role), "deny", "session", acct.id, purpose="login_locked")
            s.commit()  # keep the audit record even though the request fails
            raise AuthInvalidError("Account temporarily locked")
        if not acct or not acct.active or not verify_password(body.password, acct.password_hash):
            M.auth_failures.add(1, {"reason": "bad_credentials", "service": rt.name})
            log_event(log, "login.failed", level=logging.WARNING, reason="bad_credentials", audit=True,
                      source=request.client.host if request.client else None)
            if acct:
                acct.failed_attempts += 1
                if acct.failed_attempts >= MAX_FAILED:
                    acct.locked_until = now + timedelta(minutes=LOCK_MINUTES)
                audit(s, db, User(sub=acct.id, role=acct.role), "deny", "session", acct.id, purpose="login_failed")
            s.commit()  # persist failed-attempt counter and audit before failing the request
            raise AuthInvalidError("Invalid username or password")
        acct.failed_attempts, acct.locked_until = 0, None
        ttl = get_settings().jwt_ttl_minutes
        token = issue_token(acct.id, acct.role, patient_id=acct.patient_id, staff_id=acct.staff_id, ttl_minutes=ttl)
        audit(s, db, User(sub=acct.id, role=acct.role), "write", "session", acct.id, purpose="login")
        log_event(log, "login.succeeded", user_role=acct.role)
        return TokenResponse(access_token=token, expires_in=ttl * 60, role=acct.role)

    @r.get("/auth/me")
    def me(request: Request) -> dict:
        u = authenticate(request)
        return {"sub": u.sub, "role": u.role, "patient_id": u.patient_id, "staff_id": u.staff_id}

    @r.get("/roles")
    def roles(user: User = Depends(require_role("administrator", "sre")), s: Session = Depends(rt.session())) -> list[dict]:
        return [{"name": x.name, "description": x.description} for x in s.execute(select(Role)).scalars()]

    @r.post("/users", status_code=201)
    def create_user(body: CreateUser, user: User = Depends(require_role("administrator", "receptionist", "system")),
                    s: Session = Depends(rt.session())) -> dict:
        if body.role not in ROLES or body.role == "system":
            raise ValidationError("Unknown role")
        if user.role == "receptionist" and body.role != "patient":
            raise ValidationError("Receptionists may only create patient accounts")
        if s.execute(select(UserAccount).where(UserAccount.username == body.username)).first():
            raise ConflictError("Username already exists")
        acct = UserAccount(id="U-" + uuid.uuid4().hex[:8], username=body.username, password_hash=hash_password(body.password),
                           role=body.role, patient_id=body.patient_id, staff_id=body.staff_id, active=True, failed_attempts=0)
        s.add(acct)
        audit(s, db, user, "write", "user", acct.id, patient_id=body.patient_id, purpose="account_admin")
        return {"id": acct.id, "username": acct.username, "role": acct.role}

    return r
