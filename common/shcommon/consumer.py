"""Idempotent event consumer base (section 4.3 / Phase 8).

For each message: validate envelope -> skip duplicates (processed_events) -> continue the
producer's trace -> run the handler and record event_id in ONE transaction -> ack.
Invalid envelopes are poison messages: dead-lettered at once, recorded in failed_work.
"""
from __future__ import annotations

import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .bus import EventBus
from .context import set_correlation_id
from .db import Database, utcnow
from .errors import PoisonMessageError
from .events import EventEnvelope
from .logging import get_logger, log_event
from .telemetry import M, context_from_traceparent, get_tracer

log = get_logger("consumer")
EventHandler = Callable[[Session, EventEnvelope], None]


class EventConsumer:
    def __init__(self, db: Database, bus: EventBus, service: str, subscription: str | None = None):
        self.db, self.bus, self.service = db, bus, service
        self.subscription = subscription or service
        self.handlers: dict[str, EventHandler] = {}
        self.topics: set[str] = set()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        bus.on_dead_letter = self._on_dead_letter

    def on(self, event_type: str, topic: str) -> Callable[[EventHandler], EventHandler]:
        def deco(fn: EventHandler) -> EventHandler:
            self.handlers[event_type] = fn
            self.topics.add(topic)
            return fn
        return deco

    def register_with(self, bus: EventBus) -> None:
        if hasattr(bus, "register"):
            for t in self.topics:
                bus.register(t, self.subscription)  # type: ignore[attr-defined]

    # ---- message handling ----
    def handle_raw(self, raw: str, delivery_count: int = 1) -> None:
        try:
            env = EventEnvelope.model_validate(json.loads(raw))
        except (json.JSONDecodeError, PydanticValidationError, TypeError) as e:
            raise PoisonMessageError(f"Malformed event envelope: {type(e).__name__}") from e
        handler = self.handlers.get(env.event_type)
        if handler is None:
            return  # not interested: acknowledge
        set_correlation_id(env.correlation_id)
        ctx = context_from_traceparent(env.traceparent)
        with get_tracer().start_as_current_span("event.consume", context=ctx) as span:
            span.set_attribute("event_type", env.event_type)
            span.set_attribute("event_id", env.event_id)
            span.set_attribute("delivery_count", delivery_count)
            span.set_attribute("correlation_id", env.correlation_id)
            pe = self.db.infra.processed_events
            with self.db.session() as s:
                dup = s.execute(select(pe.c.event_id).where(pe.c.event_id == env.event_id, pe.c.consumer == self.subscription)).first()
                if dup:
                    span.set_attribute("duplicate", True)
                    log_event(log, "event.duplicate_ignored", event_type=env.event_type, patient_ref=env.patient_ref)
                    return
                try:
                    handler(s, env)
                except (KeyError, ValueError, PydanticValidationError) as e:
                    raise PoisonMessageError(f"Invalid event data: {type(e).__name__}") from e
                try:
                    s.execute(pe.insert().values(event_id=env.event_id, consumer=self.subscription, processed_at=utcnow()))
                    s.flush()
                except IntegrityError:
                    s.rollback()  # concurrent duplicate processed elsewhere
                    return
            M.events_consumed.add(1, {"event_type": env.event_type, "service": self.service})
            try:
                occurred = datetime.fromisoformat(env.occurred_at.replace("Z", "+00:00"))
                M.events_latency_ms.record((datetime.now(UTC) - occurred).total_seconds() * 1000,
                                           {"event_type": env.event_type})
            except ValueError:
                pass
            log_event(log, "event.consumed", event_type=env.event_type, patient_ref=env.patient_ref,
                      delivery_count=delivery_count)

    def _on_dead_letter(self, topic: str, sub: str, raw: str, reason: str) -> None:
        event_type, ref = "unknown", None
        try:
            doc: dict[str, Any] = json.loads(raw)
            event_type, ref = doc.get("event_type", "unknown"), doc.get("event_id")
        except Exception:
            pass
        M.events_dead_lettered.add(1, {"event_type": event_type, "service": self.service})
        fw = self.db.infra.failed_work
        try:
            with self.db.session() as s:
                s.execute(fw.insert().values(kind="dead_letter", reference=ref or f"raw-{abs(hash(raw))}",
                                             error_code="EVENT_DEAD_LETTER",
                                             payload={"topic": topic, "subscription": sub, "reason": reason[:200]},
                                             resolved=False, created_at=utcnow()))
        except IntegrityError:
            pass

    # ---- running ----
    def process_pending(self) -> int:
        """Drain each subscribed topic once (tests and scripts)."""
        self.register_with(self.bus)
        total = 0
        for t in sorted(self.topics):
            while True:
                n = self.bus.poll(t, self.subscription, self.handle_raw)
                total += n
                if n == 0:
                    break
        return total

    def start(self) -> None:
        self.register_with(self.bus)
        for t in sorted(self.topics):
            th = threading.Thread(target=self.bus.run_subscription, args=(t, self.subscription, self.handle_raw, self._stop),
                                  name=f"consumer-{t}", daemon=True)
            th.start()
            self._threads.append(th)

    def stop(self) -> None:
        self._stop.set()
