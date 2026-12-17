"""Transactional outbox (section 4.3).

publish_event() writes the event into the outbox table inside the caller's transaction.
OutboxRelay publishes pending rows to the bus and marks them sent. If the bus is down the
rows stay pending and are retried; nothing is lost.
"""
from __future__ import annotations

import threading
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .bus import EventBus
from .db import Database, utcnow
from .events import build_envelope, topic_for
from .logging import get_logger, log_event
from .telemetry import M, get_tracer

log = get_logger("outbox")


def publish_event(session: Session, db: Database, event_type: str, data: dict[str, Any],
                  patient_id: str | None = None, version: int = 1) -> dict[str, Any]:
    env = build_envelope(event_type, data, patient_id=patient_id, version=version)
    session.execute(db.infra.outbox.insert().values(
        event_id=env["event_id"], event_type=event_type, topic=topic_for(event_type), payload=env,
        status="pending", attempts=0, created_at=utcnow(),
    ))
    return env


class OutboxRelay:
    def __init__(self, db: Database, bus: EventBus, service: str, interval_s: float = 1.0, batch: int = 50):
        self.db, self.bus, self.service, self.interval_s, self.batch = db, bus, service, interval_s, batch
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def relay_once(self) -> int:
        ob = self.db.infra.outbox
        sent = 0
        with self.db.session() as s:
            rows = s.execute(select(ob).where(ob.c.status == "pending").order_by(ob.c.id).limit(self.batch)).mappings().all()
        tracer = get_tracer()
        for row in rows:
            with tracer.start_as_current_span("event.publish") as span:
                span.set_attribute("event_type", row["event_type"])
                span.set_attribute("event_id", row["event_id"])
                span.set_attribute("messaging.destination.name", row["topic"])
                try:
                    self.bus.publish(row["topic"], row["payload"])
                except Exception as e:
                    span.record_exception(e)
                    log_event(log, "event.publish_failed", level=40, event_type=row["event_type"],
                              error_code="EVENT_PUBLISH_FAILED")
                    with self.db.session() as s:
                        s.execute(update(ob).where(ob.c.id == row["id"]).values(attempts=ob.c.attempts + 1))
                    break  # keep ordering; retry on next tick
            with self.db.session() as s:
                s.execute(update(ob).where(ob.c.id == row["id"]).values(status="sent", sent_at=utcnow()))
            M.events_published.add(1, {"event_type": row["event_type"], "service": self.service})
            sent += 1
        return sent

    def backlog(self) -> int:
        from sqlalchemy import func

        ob = self.db.infra.outbox
        with self.db.session() as s:
            return s.execute(select(func.count()).select_from(ob).where(ob.c.status == "pending")).scalar_one()

    def start(self) -> None:
        def loop():
            while not self._stop.is_set():
                try:
                    if self.relay_once() == 0:
                        self._stop.wait(self.interval_s)
                except Exception:
                    log.exception("outbox relay error", extra={"event": "outbox.relay_error"})
                    self._stop.wait(self.interval_s * 2)

        self._thread = threading.Thread(target=loop, name="outbox-relay", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
