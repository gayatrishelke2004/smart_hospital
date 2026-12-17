"""Event envelope (section 4.3) and the event -> topic routing table (section 4.2).

Events are facts in the past tense. They carry identifiers and references, never names
or clinical free text. Every envelope carries correlation_id and W3C traceparent so the
consumer continues the producer's trace, even after waiting in a queue.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from .config import get_settings
from .context import get_correlation_id
from .privacy import patient_ref as make_patient_ref
from .telemetry import current_traceparent

EVENT_TOPICS: dict[str, str] = {
    "PatientRegistered": "patient-events",
    "AppointmentBooked": "appointment-events",
    "AppointmentRescheduled": "appointment-events",
    "AppointmentCancelled": "appointment-events",
    "AppointmentNoShow": "appointment-events",
    "WaitlistSlotOffered": "appointment-events",
    "PatientCheckedIn": "appointment-events",
    "LabOrdered": "emr-events",
    "PrescriptionIssued": "emr-events",
    "EncounterClosed": "emr-events",
    "LabResultReady": "lab-events",
    "CriticalLabValueDetected": "lab-events",
    "CriticalLabValueAcknowledged": "lab-events",
    "MedicationDispensed": "pharmacy-events",
    "StockBelowReorderLevel": "pharmacy-events",
    "PatientAdmitted": "bed-events",
    "PatientTransferred": "bed-events",
    "PatientDischarged": "bed-events",
    "AdmissionCancelled": "bed-events",
    "InvoiceGenerated": "billing-events",
    "PaymentReceived": "billing-events",
    "NotificationRequested": "notification-events",
}

# subscriptions per topic (consumer services / agents). Used by infra scripts and docs.
SUBSCRIPTIONS: dict[str, list[str]] = {
    "patient-events": ["billing-service", "emr-service", "notification-service"],
    "appointment-events": ["notification-service", "doctor-staff-service", "emr-service", "orchestrator"],
    "emr-events": ["lab-service", "pharmacy-service", "billing-service", "orchestrator"],
    "lab-events": ["emr-service", "notification-service", "billing-service", "orchestrator"],
    "pharmacy-events": ["billing-service", "emr-service", "notification-service", "orchestrator"],
    "bed-events": ["billing-service", "emr-service", "notification-service", "orchestrator"],
    "billing-events": ["notification-service"],
    "notification-events": ["notification-service"],
}


def topic_for(event_type: str) -> str:
    try:
        return EVENT_TOPICS[event_type]
    except KeyError as e:
        raise ValueError(f"Unknown event type {event_type}") from e


class EventEnvelope(BaseModel):
    event_id: str
    event_type: str
    event_version: int = 1
    occurred_at: str
    producer: str
    correlation_id: str
    traceparent: str | None = None
    patient_ref: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


def build_envelope(event_type: str, data: dict[str, Any], patient_id: str | None = None,
                   version: int = 1) -> dict[str, Any]:
    topic_for(event_type)  # validate
    return EventEnvelope(
        event_id=uuid.uuid4().hex,
        event_type=event_type,
        event_version=version,
        occurred_at=datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        producer=get_settings().service_name,
        correlation_id=get_correlation_id(),
        traceparent=current_traceparent(),
        patient_ref=make_patient_ref(patient_id),
        data=data,
    ).model_dump()
