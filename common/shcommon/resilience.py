"""Timeouts, retries with backoff and a circuit breaker for every outbound call.

ServiceClient (sync, used by services) and AsyncServiceClient (used by agents/MCP servers)
propagate x-correlation-id, W3C traceparent and the caller's (or a service) token.
"""
from __future__ import annotations

import asyncio
import random
import threading
import time
from typing import Any

import httpx
from opentelemetry import propagate

from .auth import service_token
from .config import get_settings, service_url
from .context import get_correlation_id
from .errors import (
    AppError,
    AuthForbiddenError,
    AuthInvalidError,
    ConflictError,
    DependencyTimeoutError,
    DependencyUnavailableError,
    NotFoundError,
    ValidationError,
)
from .logging import get_logger, log_event

log = get_logger("resilience")
IDEMPOTENT = {"GET", "HEAD", "PUT", "DELETE", "OPTIONS"}


class CircuitOpenError(DependencyUnavailableError):
    pass


class CircuitBreaker:
    """closed -> open after N consecutive failures -> half-open after reset_s -> closed on success."""

    def __init__(self, name: str, failure_threshold: int = 5, reset_s: float = 30.0):
        self.name, self.failure_threshold, self.reset_s = name, failure_threshold, reset_s
        self.failures, self.opened_at, self.state = 0, 0.0, "closed"
        self._lock = threading.Lock()

    def before_call(self) -> None:
        with self._lock:
            if self.state == "open":
                if time.monotonic() - self.opened_at >= self.reset_s:
                    self.state = "half_open"
                    log_event(log, "circuit.half_open", dependency=self.name)
                else:
                    raise CircuitOpenError(f"Circuit open for {self.name}")

    def on_success(self) -> None:
        with self._lock:
            if self.state != "closed":
                log_event(log, "circuit.closed", dependency=self.name)
            self.failures, self.state = 0, "closed"

    def on_failure(self) -> None:
        with self._lock:
            self.failures += 1
            if self.state == "half_open" or self.failures >= self.failure_threshold:
                if self.state != "open":
                    log_event(log, "circuit.opened", level=30, dependency=self.name, count=self.failures)
                self.state, self.opened_at = "open", time.monotonic()


_breakers: dict[str, CircuitBreaker] = {}


def breaker_for(name: str) -> CircuitBreaker:
    s = get_settings()
    if name not in _breakers:
        _breakers[name] = CircuitBreaker(name, s.breaker_failure_threshold, s.breaker_reset_s)
    return _breakers[name]


def backoff_delay(attempt: int, base: float = 0.2, cap: float = 5.0) -> float:
    return min(cap, base * (2 ** attempt)) * (0.5 + random.random() / 2)


def _headers(token: str | None) -> dict[str, str]:
    h = {"x-correlation-id": get_correlation_id()}
    propagate.inject(h)
    h["authorization"] = f"Bearer {token or service_token()}"
    return h


def _raise_for(resp: httpx.Response, dep: str) -> None:
    if resp.status_code < 400:
        return
    try:
        msg = resp.json().get("error", {}).get("message", resp.text)
    except Exception:
        msg = resp.text
    mapping = {400: ValidationError, 401: AuthInvalidError, 403: AuthForbiddenError, 404: NotFoundError,
               409: ConflictError, 422: ValidationError}
    if resp.status_code in mapping:
        raise mapping[resp.status_code](f"{dep}: {msg}")
    raise DependencyUnavailableError(f"{dep} returned {resp.status_code}")


class ServiceClient:
    """Sync client for internal service calls."""

    def __init__(self, service: str, base_url: str | None = None, transport: httpx.BaseTransport | None = None):
        s = get_settings()
        self.service = service
        self.base_url = base_url or service_url(service)
        self.breaker = breaker_for(service)
        self.retries = s.http_retries
        self._client = httpx.Client(base_url=self.base_url, timeout=s.http_timeout_s, transport=transport)

    def request(self, method: str, path: str, token: str | None = None, **kw: Any) -> Any:
        attempts = self.retries if method.upper() in IDEMPOTENT else 1
        last: Exception | None = None
        for attempt in range(attempts):
            self.breaker.before_call()
            try:
                resp = self._client.request(method, path, headers=_headers(token), **kw)
                if resp.status_code >= 500:
                    raise DependencyUnavailableError(f"{self.service} returned {resp.status_code}")
                self.breaker.on_success()
                _raise_for(resp, self.service)
                return resp.json() if resp.content else None
            except httpx.TimeoutException as e:
                last = DependencyTimeoutError(f"{self.service} timed out")
                last.__cause__ = e
            except (httpx.TransportError, DependencyUnavailableError) as e:
                last = e if isinstance(e, AppError) else DependencyUnavailableError(f"{self.service} unavailable")
            self.breaker.on_failure()
            if attempt < attempts - 1:
                time.sleep(backoff_delay(attempt))
        assert last is not None
        raise last

    def get(self, path: str, **kw: Any) -> Any:
        return self.request("GET", path, **kw)

    def post(self, path: str, **kw: Any) -> Any:
        return self.request("POST", path, **kw)


class AsyncServiceClient:
    """Async variant for agents and MCP servers.

    httpx.AsyncClient connections belong to one event loop; background threads that run their
    own loop (event-triggered agent runs) get their own client, so pools are never shared.
    """

    def __init__(self, service: str, base_url: str | None = None, transport: httpx.AsyncBaseTransport | None = None):
        s = get_settings()
        self.service = service
        self.base_url = base_url or service_url(service)
        self.breaker = breaker_for(service)
        self.retries = s.http_retries
        self._timeout, self._transport = s.http_timeout_s, transport
        self._clients: dict[int, httpx.AsyncClient] = {}

    @property
    def _client(self) -> httpx.AsyncClient:
        key = id(asyncio.get_running_loop())
        if key not in self._clients:
            self._clients[key] = httpx.AsyncClient(base_url=self.base_url, timeout=self._timeout, transport=self._transport)
        return self._clients[key]

    async def request(self, method: str, path: str, token: str | None = None, **kw: Any) -> Any:
        attempts = self.retries if method.upper() in IDEMPOTENT else 1
        last: Exception | None = None
        for attempt in range(attempts):
            self.breaker.before_call()
            try:
                resp = await self._client.request(method, path, headers=_headers(token), **kw)
                if resp.status_code >= 500:
                    raise DependencyUnavailableError(f"{self.service} returned {resp.status_code}")
                self.breaker.on_success()
                _raise_for(resp, self.service)
                return resp.json() if resp.content else None
            except httpx.TimeoutException:
                last = DependencyTimeoutError(f"{self.service} timed out")
            except (httpx.TransportError, DependencyUnavailableError) as e:
                last = e if isinstance(e, AppError) else DependencyUnavailableError(f"{self.service} unavailable")
            self.breaker.on_failure()
            if attempt < attempts - 1:
                await asyncio.sleep(backoff_delay(attempt))
        assert last is not None
        raise last

    async def get(self, path: str, **kw: Any) -> Any:
        return await self.request("GET", path, **kw)

    async def post(self, path: str, **kw: Any) -> Any:
        return await self.request("POST", path, **kw)
