"""Service template (Phase 3). Every service is built the same way:

    rt = ServiceRuntime("appointment-service", Base)
    app = rt.build_app([router], seed=seed_fn)

which gives: JSON logging, OpenTelemetry, correlation-id middleware, error handlers,
/health and /ready probes, the outbox relay, event consumers, extra background loops
and the failed-work re-drive endpoints.
"""
from __future__ import annotations

import os
import threading
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, Depends, FastAPI
from sqlalchemy import select, update
from sqlalchemy.orm import DeclarativeBase, Session

from .auth import User, require_role
from .bus import EventBus, make_bus
from .config import get_settings
from .consumer import EventConsumer
from .db import Database
from .errors import DependencyUnavailableError, NotFoundError, install_error_handlers
from .logging import get_logger, log_event, setup_logging
from .middleware import CorrelationIdMiddleware
from .outbox import OutboxRelay
from .telemetry import setup_telemetry

log = get_logger("runtime")


class ServiceRuntime:
    def __init__(self, name: str, base: type[DeclarativeBase], database_url: str | None = None,
                 bus: EventBus | None = None, start_workers: bool | None = None):
        s = get_settings()
        self.name = name
        self.db = Database(database_url or s.database_url, base)
        self.bus = bus or make_bus(s)
        self.consumer = EventConsumer(self.db, self.bus, name, s.subscription_name or name)
        self.relay = OutboxRelay(self.db, self.bus, name, s.outbox_relay_interval_s)
        self.start_workers = s.start_background_workers if start_workers is None else start_workers
        self.loops: list[tuple[str, Callable[[], Any], float]] = []
        self._stop = threading.Event()

    # dependency that yields a transactional session
    def session(self):
        return self.db.dependency()

    def add_loop(self, name: str, fn: Callable[[], Any], interval_s: float) -> None:
        """Periodic background job (e.g. reminder scheduler, approval expiry)."""
        self.loops.append((name, fn, interval_s))

    def _run_loop(self, name: str, fn: Callable[[], Any], interval: float) -> None:
        while not self._stop.is_set():
            try:
                fn()
            except Exception:
                log.exception("background loop failed", extra={"event": "loop.error", "operation": name})
            self._stop.wait(interval)

    def build_app(self, routers: list[APIRouter], seed: Callable[[Session], None] | None = None,
                  description: str = "") -> FastAPI:
        s = get_settings()
        setup_logging(self.name, s.log_level)

        @asynccontextmanager
        async def lifespan(app: FastAPI):
            if os.environ.get("AUTO_CREATE_SCHEMA", "true").lower() == "true":
                self.db.create_all()
            if seed:
                with self.db.session() as sess:
                    seed(sess)
            if self.start_workers:
                self.relay.start()
                if self.consumer.handlers:
                    self.consumer.start()
                for name, fn, interval in self.loops:
                    threading.Thread(target=self._run_loop, args=(name, fn, interval), daemon=True, name=name).start()
            log_event(log, "service.started", operation=self.name)
            yield
            self._stop.set()
            self.relay.stop()
            self.consumer.stop()

        app = FastAPI(title=self.name, version="1.0", description=description, lifespan=lifespan)
        app.state.runtime = self
        app.add_middleware(CorrelationIdMiddleware)
        install_error_handlers(app)
        setup_telemetry(self.name, app)

        @app.get("/health", tags=["ops"])
        def health() -> dict[str, str]:
            return {"status": "ok", "service": self.name}

        @app.get("/ready", tags=["ops"])
        def ready() -> dict[str, Any]:
            checks: dict[str, str] = {}
            try:
                self.db.ping()
                checks["database"] = "ok"
            except Exception as e:
                raise DependencyUnavailableError("database not ready") from e
            try:
                self.bus.ping()
                checks["bus"] = "ok"
            except Exception as e:
                raise DependencyUnavailableError("message bus not ready") from e
            return {"status": "ready", "checks": checks}

        for r in routers:
            app.include_router(r)
        app.include_router(self._admin_router())
        return app

    def _admin_router(self) -> APIRouter:
        r = APIRouter(prefix="/v1/admin", tags=["ops"])
        ops = require_role("administrator", "sre", "system")

        @r.get("/failed-work")
        def list_failed(user: User = Depends(ops), s: Session = Depends(self.session())) -> list[dict]:
            fw = self.db.infra.failed_work
            rows = s.execute(select(fw).where(fw.c.resolved.is_(False)).order_by(fw.c.id.desc()).limit(200)).mappings().all()
            return [dict(r) for r in rows]

        @r.post("/failed-work/{item_id}/redrive")
        def redrive(item_id: int, user: User = Depends(ops), s: Session = Depends(self.session())) -> dict:
            fw = self.db.infra.failed_work
            row = s.execute(select(fw).where(fw.c.id == item_id)).mappings().first()
            if not row:
                raise NotFoundError("failed work item not found")
            replayed = 0
            payload = row["payload"] or {}
            if row["kind"] == "dead_letter" and payload.get("topic"):
                replayed = self.bus.replay_dead_letters(payload["topic"], payload.get("subscription", self.consumer.subscription))
            s.execute(update(fw).where(fw.c.id == item_id).values(resolved=True))
            log_event(log, "failed_work.redriven", reference=row["reference"], count=replayed, user_role=user.role)
            return {"id": item_id, "replayed": replayed}

        @r.get("/outbox")
        def outbox_backlog(user: User = Depends(ops)) -> dict:
            return {"pending": self.relay.backlog()}

        return r
