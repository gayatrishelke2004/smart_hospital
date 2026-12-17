"""Notification service (NOT-1): templates, scheduling (24 h and 2 h reminders), mock SMS /
email / pager, delivery status, retries with backoff, dead-lettering, idempotent sending."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from shcommon.app_factory import ServiceRuntime
from shcommon.auth import STAFF, User, require_role
from shcommon.db import utcnow
from shcommon.errors import AppError, NotFoundError, ValidationError
from shcommon.logging import get_logger, log_event
from shcommon.resilience import ServiceClient, backoff_delay
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import Notification, Template
from .providers import PROVIDERS, ProviderError

log = get_logger("notification")
MAX_ATTEMPTS = 5

TEMPLATES = {
    "welcome": ("Welcome to CityCare", "Your patient id is {patient_id}. Reply STOP to opt out of reminders."),
    "appointment_confirmed": ("Appointment confirmed", "Appointment {appointment_id} confirmed for {slot} ({department})."),
    "appointment_reminder_24h": ("Appointment tomorrow", "Reminder: appointment {appointment_id} at {slot} ({department})."),
    "appointment_reminder_2h": ("Appointment in 2 hours", "Reminder: appointment {appointment_id} at {slot}. Please arrive 15 minutes early."),
    "appointment_cancelled": ("Appointment cancelled", "Appointment {appointment_id} on {slot} has been cancelled."),
    "waitlist_offer": ("A slot is available", "A {department} slot at {slot} is available. Reply YES within 30 minutes to book."),
    "lab_result_ready": ("Lab results ready", "Results for order {order_id} are ready for review."),
    "critical_lab_value": ("URGENT critical lab value", "CRITICAL value on order {order_id} ({test}). Acknowledge alert {alert_id} now."),
    "stock_low": ("Stock below reorder level", "{drug_id} is at {level} units (reorder level {reorder_level})."),
    "admitted": ("Admission", "Admission {admission_id} recorded. Ward: {ward}."),
    "discharged": ("Discharge", "Discharge for admission {admission_id} recorded. Instructions are in the patient portal."),
    "invoice_generated": ("Your bill", "Invoice {invoice_id} for {amount} has been generated. View it in the patient portal."),
    "payment_received": ("Payment received", "Payment of {amount} received for invoice {invoice_id}. Thank you."),
    "generic": ("CityCare update", "{message}"),
}

# synthetic staff directory for pager/email targets (no real people)
STAFF_DIRECTORY = {"pharmacy-store": ("email", "pharmacy-store@citycare.example")}


class ContactResolver:
    def __init__(self) -> None:
        self.patients = ServiceClient("patient")

    def resolve(self, recipient_type: str, recipient_id: str, channel: str | None) -> tuple[str, str]:
        if recipient_type == "staff":
            if recipient_id in STAFF_DIRECTORY:
                return STAFF_DIRECTORY[recipient_id]
            return (channel or "pager", f"{recipient_id.lower()}@pager.citycare.example")
        c = self.patients.get(f"/v1/patients/{recipient_id}/contact")
        ch = channel or c.get("channel") or "sms"
        return ch, (c.get("phone") if ch == "sms" else c.get("email")) or ""


def seed(s: Session) -> None:
    for code, (subject, body) in TEMPLATES.items():
        if not s.get(Template, code):
            s.add(Template(code=code, subject=subject, body=body))


def schedule(s: Session, key: str, recipient_type: str, recipient_id: str, template: str, variables: dict,
             when: datetime | None = None, group_key: str | None = None, priority: str = "normal", channel: str | None = None) -> bool:
    """Idempotent: the same key never creates a second notification."""
    if s.execute(select(Notification.id).where(Notification.idempotency_key == key)).first():
        return False
    try:
        with s.begin_nested():
            s.add(Notification(idempotency_key=key, recipient_type=recipient_type, recipient_id=recipient_id, template=template,
                               variables=variables, scheduled_for=when or utcnow(), group_key=group_key, priority=priority,
                               channel=channel, status="scheduled"))
    except IntegrityError:
        return False
    return True


def cancel_pending(s: Session, group_key: str, templates: tuple[str, ...]) -> None:
    s.execute(update(Notification).where(Notification.group_key == group_key, Notification.status == "scheduled",
                                         Notification.template.in_(templates)).values(status="cancelled"))


class NotificationIn(BaseModel):
    recipient_type: str = Field(pattern="^(patient|staff)$")
    recipient_id: str
    template: str
    variables: dict = Field(default_factory=dict)
    idempotency_key: str = Field(min_length=3, max_length=120)
    channel: str | None = Field(None, pattern="^(sms|email|pager)$")
    priority: str = Field("normal", pattern="^(normal|urgent)$")


def n_dict(n: Notification) -> dict:
    return {"notification_id": n.id, "template": n.template, "recipient_type": n.recipient_type, "recipient_id": n.recipient_id,
            "status": n.status, "attempts": n.attempts, "scheduled_for": n.scheduled_for.isoformat(),
            "sent_at": n.sent_at.isoformat() if n.sent_at else None, "provider_ref": n.provider_ref, "last_error": n.last_error}


def dispatch_due(rt: ServiceRuntime, limit: int = 50) -> dict[str, int]:
    """Send due notifications; failures retried with backoff, then dead-lettered."""
    resolver: ContactResolver = rt.contacts  # type: ignore[attr-defined]
    stats = {"sent": 0, "failed": 0, "dead": 0}
    with rt.db.session() as s:
        due = s.execute(select(Notification).where(Notification.status.in_(("scheduled", "failed")),
                                                   Notification.scheduled_for <= utcnow())
                        .order_by(Notification.priority.desc(), Notification.scheduled_for).limit(limit)).scalars().all()
        for n in due:
            tpl = s.get(Template, n.template)
            try:
                channel, address = resolver.resolve(n.recipient_type, n.recipient_id, n.channel)
                body = tpl.body.format(**n.variables)
                n.provider_ref = PROVIDERS[channel].send(address, tpl.subject, body)
                n.status, n.sent_at, n.channel = "sent", utcnow(), channel
                n.attempts += 1
                stats["sent"] += 1
            except (ProviderError, AppError, KeyError) as e:
                n.attempts += 1
                n.last_error = type(e).__name__[:60]
                if n.attempts >= MAX_ATTEMPTS:
                    n.status = "dead"
                    stats["dead"] += 1
                    s.execute(rt.db.infra.failed_work.insert().values(kind="notification", reference=str(n.id),
                                                                      error_code="NOTIFICATION_FAILED",
                                                                      payload={"template": n.template}, resolved=False,
                                                                      created_at=utcnow()))
                    log_event(log, "notification.dead", level=logging.ERROR, resource_id=str(n.id), error_code="NOTIFICATION_FAILED")
                else:
                    n.status = "failed"
                    n.scheduled_for = utcnow() + timedelta(seconds=backoff_delay(n.attempts, base=5, cap=300))
                    stats["failed"] += 1
    return stats


def build_router(rt: ServiceRuntime) -> APIRouter:
    r = APIRouter(prefix="/v1/notifications", tags=["notifications"])
    if not hasattr(rt, "contacts"):
        rt.contacts = ContactResolver()  # type: ignore[attr-defined]

    @r.post("", status_code=201)
    def create(body: NotificationIn, user: User = Depends(require_role("system", *STAFF)), s: Session = Depends(rt.session())) -> dict:
        if body.template not in TEMPLATES:
            raise ValidationError("Unknown template")
        created = schedule(s, body.idempotency_key, body.recipient_type, body.recipient_id, body.template, body.variables,
                           priority=body.priority, channel=body.channel)
        n = s.execute(select(Notification).where(Notification.idempotency_key == body.idempotency_key)).scalar_one()
        return {**n_dict(n), "created": created}

    @r.get("/{nid}")
    def get(nid: int, user: User = Depends(require_role("system", *STAFF)), s: Session = Depends(rt.session())) -> dict:
        n = s.get(Notification, nid)
        if not n:
            raise NotFoundError("Notification not found")
        return n_dict(n)

    @r.get("")
    def list_(recipient_id: str, user: User = Depends(require_role("system", *STAFF)), s: Session = Depends(rt.session())) -> list[dict]:
        return [n_dict(n) for n in s.execute(select(Notification).where(Notification.recipient_id == recipient_id)
                                             .order_by(Notification.id)).scalars()]

    @r.post("/dispatch")
    def dispatch(user: User = Depends(require_role("system", "sre", "administrator"))) -> dict:
        return dispatch_due(rt)

    return r


def register_loops(rt: ServiceRuntime) -> None:
    rt.add_loop("notification-dispatch", lambda: dispatch_due(rt), 5.0)


def register_handlers(rt: ServiceRuntime) -> None:
    c = rt.consumer

    def reminders(s: Session, env, d: dict) -> None:
        slot = datetime.fromisoformat(d["slot"])
        v = {"appointment_id": d["appointment_id"], "slot": d["slot"].replace("T", " "), "department": d.get("department", "")}
        now = utcnow()
        for tpl, delta in (("appointment_reminder_24h", timedelta(hours=24)), ("appointment_reminder_2h", timedelta(hours=2))):
            when = slot - delta
            if when > now:
                schedule(s, f"{d['appointment_id']}:{d['slot']}:{tpl}", "patient", d["patient_id"], tpl, v, when=when,
                         group_key=d["appointment_id"])

    @c.on("PatientRegistered", "patient-events")
    def _welcome(s, env):
        schedule(s, f"{env.event_id}:welcome", "patient", env.data["patient_id"], "welcome", {"patient_id": env.data["patient_id"]})

    @c.on("AppointmentBooked", "appointment-events")
    def _booked(s, env):
        d = env.data
        schedule(s, f"{env.event_id}:confirm", "patient", d["patient_id"], "appointment_confirmed",
                 {"appointment_id": d["appointment_id"], "slot": d["slot"].replace("T", " "), "department": d.get("department", "")},
                 group_key=d["appointment_id"])
        reminders(s, env, d)

    @c.on("AppointmentRescheduled", "appointment-events")
    def _resched(s, env):
        d = env.data
        cancel_pending(s, d["appointment_id"], ("appointment_reminder_24h", "appointment_reminder_2h"))
        schedule(s, f"{env.event_id}:confirm", "patient", d["patient_id"], "appointment_confirmed",
                 {"appointment_id": d["appointment_id"], "slot": d["slot"].replace("T", " "), "department": d.get("department", "")},
                 group_key=d["appointment_id"])
        reminders(s, env, d)

    @c.on("AppointmentCancelled", "appointment-events")
    def _cancelled(s, env):
        d = env.data
        cancel_pending(s, d["appointment_id"], ("appointment_reminder_24h", "appointment_reminder_2h"))
        schedule(s, f"{env.event_id}:cancel", "patient", d["patient_id"], "appointment_cancelled",
                 {"appointment_id": d["appointment_id"], "slot": d["slot"].replace("T", " ")})

    @c.on("WaitlistSlotOffered", "appointment-events")
    def _offer(s, env):
        d = env.data
        schedule(s, f"{env.event_id}:offer", "patient", d["patient_id"], "waitlist_offer",
                 {"slot": d["slot"].replace("T", " "), "department": d["department"]}, priority="urgent")

    @c.on("LabResultReady", "lab-events")
    def _lab(s, env):
        d = env.data
        if d.get("doctor_id"):
            schedule(s, f"{env.event_id}:doctor", "staff", d["doctor_id"], "lab_result_ready", {"order_id": d["order_id"]})

    @c.on("CriticalLabValueDetected", "lab-events")
    def _critical(s, env):
        d = env.data
        # same key as the Lab Results Agent's notify_doctor tool -> exactly one page
        schedule(s, f"critical:{d['alert_id']}", "staff", d.get("doctor_id") or "on-call-doctor", "critical_lab_value",
                 {"order_id": d["order_id"], "test": d["test"], "alert_id": d["alert_id"]}, priority="urgent", channel="pager")

    @c.on("StockBelowReorderLevel", "pharmacy-events")
    def _stock(s, env):
        d = env.data
        schedule(s, f"stock:{d['drug_id']}:{utcnow():%Y%m%d}", "staff", "pharmacy-store", "stock_low",
                 {"drug_id": d["drug_id"], "level": d["level"], "reorder_level": d.get("reorder_level", "?")})

    @c.on("PatientAdmitted", "bed-events")
    def _adm(s, env):
        d = env.data
        schedule(s, f"{env.event_id}:adm", "patient", d["patient_id"], "admitted", {"admission_id": d["admission_id"], "ward": d["ward"]})

    @c.on("PatientDischarged", "bed-events")
    def _dis(s, env):
        d = env.data
        schedule(s, f"{env.event_id}:dis", "patient", d["patient_id"], "discharged", {"admission_id": d["admission_id"]})

    @c.on("InvoiceGenerated", "billing-events")
    def _inv(s, env):
        d = env.data
        schedule(s, f"{env.event_id}:inv", "patient", d["patient_id"], "invoice_generated",
                 {"invoice_id": d["invoice_id"], "amount": f"{d['amount']:.2f}"})

    @c.on("PaymentReceived", "billing-events")
    def _paid(s, env):
        d = env.data
        schedule(s, f"{env.event_id}:pay", "patient", d["patient_id"], "payment_received",
                 {"invoice_id": d["invoice_id"], "amount": f"{d['amount']:.2f}"})
