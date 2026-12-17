"""JWT validation and role/patient-scope checks (defence in depth, section 4.4 / 6.2).

The gateway validates tokens; every service validates again and enforces its own
role matrix. Deny by default. Forbidden calls are logged as access.denied and counted.
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field

import jwt
from fastapi import Request

from .config import get_settings
from .context import current_user_var
from .errors import AuthForbiddenError, AuthInvalidError
from .logging import get_logger, log_event
from .privacy import patient_ref
from .telemetry import M

log = get_logger("auth")

ROLES = (
    "patient", "receptionist", "doctor", "nurse", "lab_technician", "pharmacist",
    "billing_officer", "administrator", "sre", "system",
)
STAFF = ("receptionist", "doctor", "nurse", "lab_technician", "pharmacist", "billing_officer", "administrator")


@dataclass
class User:
    sub: str
    role: str
    patient_id: str | None = None  # set for role=patient
    staff_id: str | None = None    # e.g. doctor id for role=doctor
    token: str | None = field(default=None, repr=False)

    @property
    def is_system(self) -> bool:
        return self.role == "system"


def issue_token(sub: str, role: str, patient_id: str | None = None, staff_id: str | None = None,
                ttl_minutes: int | None = None) -> str:
    s = get_settings()
    now = int(time.time())
    claims = {
        "iss": s.jwt_issuer, "aud": s.jwt_audience, "sub": sub, "role": role,
        "iat": now, "exp": now + 60 * (ttl_minutes or s.jwt_ttl_minutes), "jti": uuid.uuid4().hex,
    }
    if patient_id:
        claims["patient_id"] = patient_id
    if staff_id:
        claims["staff_id"] = staff_id
    return jwt.encode(claims, s.jwt_secret, algorithm="HS256")


def service_token(service_name: str | None = None) -> str:
    """Short-lived token for service-to-service and agent-to-service calls.

    In Azure this can be replaced by a managed-identity token (Entra ID); the role claim
    'system' is only granted to internal endpoints that explicitly allow it.
    """
    return issue_token(sub=f"svc:{service_name or get_settings().service_name}", role="system", ttl_minutes=5)


def decode_token(token: str) -> User:
    s = get_settings()
    try:
        claims = jwt.decode(token, s.jwt_secret, algorithms=["HS256"], audience=s.jwt_audience, issuer=s.jwt_issuer)
    except jwt.ExpiredSignatureError as e:
        raise AuthInvalidError("Token expired") from e
    except jwt.PyJWTError as e:
        raise AuthInvalidError("Invalid token") from e
    role = claims.get("role")
    if role not in ROLES:
        raise AuthInvalidError("Unknown role")
    return User(sub=claims["sub"], role=role, patient_id=claims.get("patient_id"),
                staff_id=claims.get("staff_id"), token=token)


def _deny(reason: str, request: Request | None, role: str | None, status: int) -> None:
    service = get_settings().service_name
    M.auth_failures.add(1, {"reason": reason, "service": service})
    log_event(log, "access.denied", level=logging.WARNING, reason=reason, user_role=role or "anonymous",
              status=status, audit=True,
              operation=f"{request.method} {request.url.path}" if request else None)


def authenticate(request: Request) -> User:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        _deny("missing_token", request, None, 401)
        raise AuthInvalidError("Missing bearer token")
    try:
        user = decode_token(header.split(" ", 1)[1].strip())
    except AuthInvalidError as e:
        _deny("invalid_token", request, None, 401)
        raise e
    current_user_var.set(user)
    return user


def require_role(*roles: str):
    """FastAPI dependency: valid token AND role in `roles`. Deny by default."""
    allowed = set(roles)

    def dependency(request: Request) -> User:
        user = authenticate(request)
        if user.role not in allowed:
            _deny("role_forbidden", request, user.role, 403)
            raise AuthForbiddenError(f"Role '{user.role}' may not call this operation")
        return user

    return dependency


def ensure_patient_scope(user: User, patient_id: str, request: Request | None = None) -> None:
    """A patient may only touch their own records. Staff scope is decided by require_role."""
    if user.role == "patient" and user.patient_id != patient_id:
        _deny("patient_scope", request, user.role, 403)
        log_event(log, "access.denied.patient_scope", level=logging.WARNING, audit=True,
                  patient_ref=patient_ref(patient_id), user_role=user.role)
        raise AuthForbiddenError("Patients may only access their own records")
