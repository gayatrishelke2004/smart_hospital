"""Structured JSON logging (section 7.4).

Usage:
    log = get_logger(__name__)
    log_event(log, "appointment.booked", patient_ref=ref, user_role="patient",
              operation="POST /v1/appointments", duration_ms=212, status=201)

Audit events go to the separate 'smarthospital.audit' logger so they can be routed
to an access-controlled store.
"""
from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from opentelemetry import trace

from .context import correlation_id_var
from .privacy import mask_text, scrub

_SERVICE = "service"
_RESERVED = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime", "taskName"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        span_ctx = trace.get_current_span().get_span_context()
        doc: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": _SERVICE,
            "event": getattr(record, "event", None) or record.name,
            "message": mask_text(record.getMessage()),
            "trace_id": format(span_ctx.trace_id, "032x") if span_ctx.is_valid else None,
            "span_id": format(span_ctx.span_id, "016x") if span_ctx.is_valid else None,
            "correlation_id": correlation_id_var.get(),
        }
        extras = {k: v for k, v in record.__dict__.items() if k not in _RESERVED and k != "event"}
        doc.update(scrub(extras))
        if record.exc_info:
            # exception type and stack only; messages are masked
            doc["exception"] = mask_text(self.formatException(record.exc_info))
        return json.dumps({k: v for k, v in doc.items() if v is not None}, default=str)


def setup_logging(service_name: str, level: str = "INFO") -> None:
    global _SERVICE
    _SERVICE = service_name
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())
    for noisy in ("uvicorn.access", "azure", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str = "smarthospital") -> logging.Logger:
    if not name.startswith("smarthospital"):
        name = f"smarthospital.{name}"
    return logging.getLogger(name)


def log_event(logger: logging.Logger, event: str, level: int = logging.INFO, msg: str | None = None, **fields: Any) -> None:
    """Log a named event with structured fields (fields are scrubbed by the formatter)."""
    logger.log(level, msg or event, extra={"event": event, **fields})
