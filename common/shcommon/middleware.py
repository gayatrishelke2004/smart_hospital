"""Correlation-id middleware: read x-correlation-id or create one, put it in the request
context, the active span, every log line, outgoing calls (see resilience.py) and events."""
from __future__ import annotations

import time

from opentelemetry import trace

from .context import correlation_id_var, current_user_var, new_correlation_id
from .logging import get_logger, log_event

log = get_logger("http")
HEADER = b"x-correlation-id"
_QUIET = {"/health", "/ready"}


class CorrelationIdMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        cid = (headers.get(HEADER) or b"").decode() or new_correlation_id()
        token = correlation_id_var.set(cid)
        user_token = current_user_var.set(None)
        trace.get_current_span().set_attribute("correlation_id", cid)
        start = time.perf_counter()
        status_holder = {"status": 500}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                message.setdefault("headers", [])
                message["headers"].append((HEADER, cid.encode()))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            path = scope.get("path", "")
            if path not in _QUIET:
                user = current_user_var.get()
                log_event(log, "request.completed", operation=f"{scope.get('method')} {path}",
                          status=status_holder["status"],
                          duration_ms=round((time.perf_counter() - start) * 1000, 1),
                          user_role=getattr(user, "role", None))
            correlation_id_var.reset(token)
            current_user_var.reset(user_token)
