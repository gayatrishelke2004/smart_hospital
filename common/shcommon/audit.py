"""Append-only audit trail for every read and write of restricted data (section 6.3).

Records who (actor + role), what (action + resource), when, why (purpose) and from where.
Written to the service's audit_log table and to the 'smarthospital.audit' logger, which is
routed to a separate, access-controlled store.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from .auth import User
from .config import get_settings
from .context import get_correlation_id
from .db import Database, utcnow
from .logging import get_logger, log_event
from .privacy import patient_ref

audit_log = get_logger("smarthospital.audit")


def audit(session: Session, db: Database, user: User | None, action: str, resource_type: str,
          resource_id: str | None, patient_id: str | None = None, purpose: str | None = None,
          detail: str | None = None) -> None:
    ref = patient_ref(patient_id)
    actor = user.sub if user else "anonymous"
    role = user.role if user else "anonymous"
    session.execute(db.infra.audit_log.insert().values(
        ts=utcnow(), actor=actor, role=role, action=action, resource_type=resource_type,
        resource_id=resource_id, patient_ref=ref, purpose=purpose or "care",
        source=get_settings().service_name, detail=detail,
    ))
    log_event(audit_log, "audit.access", audit=True, action=action, resource_type=resource_type,
              resource_id=resource_id, patient_ref=ref, user_role=role, purpose=purpose or "care",
              correlation_id=get_correlation_id())
