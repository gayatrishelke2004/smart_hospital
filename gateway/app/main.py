"""Local API gateway: a development stand-in for Azure API Management.

Mirrors the APIM policies in infra/apim/: one API per service under a path prefix,
JWT validation, rate limiting, request-size limit, correlation-id header, and a
gateway.request span. In Azure, APIM is the only public endpoint; services are internal.

    /identity/v1/auth/login  -> identity-service /v1/auth/login   (public)
    /appointment/v1/...      -> appointment-service /v1/...       (token required)
    /chat/v1/...             -> orchestrator /v1/...              (token required)
"""
from __future__ import annotations

import os
import threading
import time

os.environ.setdefault("SERVICE_NAME", "api-gateway")

import httpx  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import JSONResponse, Response  # noqa: E402
from shcommon.auth import decode_token  # noqa: E402
from shcommon.context import get_correlation_id  # noqa: E402
from shcommon.errors import AuthInvalidError, install_error_handlers  # noqa: E402
from shcommon.logging import get_logger, log_event, setup_logging  # noqa: E402
from shcommon.middleware import CorrelationIdMiddleware  # noqa: E402
from shcommon.telemetry import M, get_tracer, setup_telemetry  # noqa: E402

log = get_logger("gateway")

ROUTES = {
    "identity": "IDENTITY", "patient": "PATIENT", "doctor": "DOCTOR_STAFF", "appointment": "APPOINTMENT", "emr": "EMR",
    "lab": "LAB", "pharmacy": "PHARMACY", "billing": "BILLING", "beds": "BED_WARD", "notification": "NOTIFICATION",
    "chat": "ORCHESTRATOR",
}
DEFAULT_HOSTS = {"DOCTOR_STAFF": "doctor-staff-service", "BED_WARD": "bed-ward-service", "ORCHESTRATOR": "orchestrator"}
PUBLIC = {("identity", "/v1/auth/login")}
MAX_BODY = int(os.environ.get("GATEWAY_MAX_BODY_BYTES", str(256 * 1024)))
RATE_PER_MIN = int(os.environ.get("GATEWAY_RATE_PER_MIN", "120"))
LOGIN_RATE_PER_MIN = int(os.environ.get("GATEWAY_LOGIN_RATE_PER_MIN", "10"))
HOP = {"host", "content-length", "connection", "keep-alive", "transfer-encoding", "te", "upgrade"}


def backend_url(prefix: str) -> str:
    key = ROUTES[prefix]
    return os.environ.get(f"{key}_SERVICE_URL", f"http://{DEFAULT_HOSTS.get(key, key.lower().replace('_', '-') + '-service')}:8000")


class RateLimiter:
    """Fixed-window counter per key (APIM: rate-limit-by-key)."""

    def __init__(self) -> None:
        self.windows: dict[str, tuple[int, int]] = {}
        self.lock = threading.Lock()

    def allow(self, key: str, limit: int) -> bool:
        window = int(time.time() // 60)
        with self.lock:
            w, n = self.windows.get(key, (window, 0))
            if w != window:
                w, n = window, 0
            n += 1
            self.windows[key] = (w, n)
            return n <= limit


def create_app(transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    setup_logging("api-gateway", os.environ.get("LOG_LEVEL", "INFO"))
    app = FastAPI(title="Smart Hospital API Gateway (local)", version="1.0")
    app.add_middleware(CorrelationIdMiddleware)
    install_error_handlers(app)
    setup_telemetry("api-gateway", app)
    limiter = RateLimiter()
    client = httpx.AsyncClient(timeout=float(os.environ.get("GATEWAY_TIMEOUT_S", "30")), transport=transport)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": "api-gateway"}

    @app.api_route("/{prefix}/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def proxy(prefix: str, path: str, request: Request):
        if prefix not in ROUTES:
            return JSONResponse(status_code=404, content={"error": {"code": "NOT_FOUND", "message": "Unknown API",
                                                                    "correlation_id": get_correlation_id()}})
        sub_path = "/" + path
        role = "anonymous"
        client_ip = request.client.host if request.client else "unknown"
        with get_tracer().start_as_current_span("gateway.request") as span:
            span.set_attribute("route", f"/{prefix}")
            if (prefix, sub_path) in PUBLIC:
                if not limiter.allow(f"login:{client_ip}", LOGIN_RATE_PER_MIN):
                    return _too_many()
            else:
                header = request.headers.get("authorization", "")
                if not header.lower().startswith("bearer "):
                    M.auth_failures.add(1, {"reason": "missing_token", "service": "api-gateway"})
                    raise AuthInvalidError("Missing bearer token")
                try:
                    user = decode_token(header.split(" ", 1)[1])
                except AuthInvalidError:
                    M.auth_failures.add(1, {"reason": "invalid_token", "service": "api-gateway"})
                    log_event(log, "access.denied", level=30, reason="invalid_token", audit=True, route=f"/{prefix}")
                    raise
                role = user.role
                if not limiter.allow(f"sub:{user.sub}", RATE_PER_MIN):
                    return _too_many()
            span.set_attribute("role", role)
            body = await request.body()
            if len(body) > MAX_BODY:
                return JSONResponse(status_code=413, content={"error": {"code": "VALIDATION_ERROR", "message": "Request too large",
                                                                        "correlation_id": get_correlation_id()}})
            headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP}
            headers["x-correlation-id"] = get_correlation_id()
            from opentelemetry import propagate
            propagate.inject(headers)
            try:
                resp = await client.request(request.method, backend_url(prefix) + sub_path, params=request.query_params,
                                            content=body, headers=headers)
            except httpx.TimeoutException:
                span.set_attribute("status", 504)
                return JSONResponse(status_code=504, content={"error": {"code": "DEP_TIMEOUT", "message": f"{prefix} timed out",
                                                                        "correlation_id": get_correlation_id()}})
            except httpx.TransportError:
                span.set_attribute("status", 503)
                return JSONResponse(status_code=503, content={"error": {"code": "DEP_UNAVAILABLE", "message": f"{prefix} unavailable",
                                                                        "correlation_id": get_correlation_id()}})
            span.set_attribute("status", resp.status_code)
            out_headers = {k: v for k, v in resp.headers.items() if k.lower() not in HOP | {"content-encoding"}}
            return Response(content=resp.content, status_code=resp.status_code, headers=out_headers)

    return app


def _too_many() -> JSONResponse:
    return JSONResponse(status_code=429, content={"error": {"code": "RATE_LIMITED", "message": "Too many requests",
                                                            "correlation_id": get_correlation_id()}}, headers={"retry-after": "60"})


app = create_app() if os.environ.get("SH_SKIP_MODULE_APP") != "1" else None
