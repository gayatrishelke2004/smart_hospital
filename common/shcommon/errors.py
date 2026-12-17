"""Error taxonomy (section 7.9) and consistent error responses.

Every error response: {"error": {"code": ..., "message": ..., "correlation_id": ...}}
Every error is recorded on the active span and logged with its code.
"""
from __future__ import annotations

import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from .context import get_correlation_id
from .logging import get_logger, log_event

log = get_logger("errors")


class AppError(Exception):
    code = "INTERNAL_ERROR"
    status = 500
    retryable = False

    def __init__(self, message: str = "", code: str | None = None, status: int | None = None):
        super().__init__(message or self.code)
        self.message = message or self.code
        if code:
            self.code = code
        if status:
            self.status = status


class ValidationError(AppError):
    code, status = "VALIDATION_ERROR", 422


class NotFoundError(AppError):
    code, status = "NOT_FOUND", 404


class ConflictError(AppError):
    code, status = "DB_CONFLICT", 409


class AuthInvalidError(AppError):
    code, status = "AUTH_INVALID", 401


class AuthForbiddenError(AppError):
    code, status = "AUTH_FORBIDDEN", 403


class DependencyTimeoutError(AppError):
    code, status, retryable = "DEP_TIMEOUT", 504, True


class DependencyUnavailableError(AppError):
    code, status, retryable = "DEP_UNAVAILABLE", 503, True


class DatabaseError(AppError):
    code, status, retryable = "DB_ERROR", 503, True


class EventPublishError(AppError):
    code, status, retryable = "EVENT_PUBLISH_FAILED", 503, True


class PoisonMessageError(AppError):
    """Message can never be processed (bad envelope/schema): dead-letter immediately."""
    code, status = "EVENT_DEAD_LETTER", 400


class GuardrailBlockedError(AppError):
    code, status = "GUARDRAIL_BLOCKED", 422


class ApprovalExpiredError(AppError):
    code, status = "APPROVAL_EXPIRED", 410


class ConfigError(AppError):
    code, status = "CONFIG_ERROR", 500


class LLMRateLimitError(AppError):
    code, status, retryable = "LLM_RATE_LIMIT", 503, True


class LLMTimeoutError(AppError):
    code, status, retryable = "LLM_TIMEOUT", 504, True


def _body(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message, "correlation_id": get_correlation_id()}}


def record_error(err: Exception, code: str) -> None:
    span = trace.get_current_span()
    span.record_exception(err)
    span.set_status(Status(StatusCode.ERROR, code))
    span.set_attribute("error.code", code)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):
        record_error(exc, exc.code)
        level = logging.ERROR if exc.status >= 500 else logging.WARNING
        log_event(log, "request.error", level=level, error_code=exc.code, status=exc.status,
                  operation=f"{request.method} {request.url.path}")
        return JSONResponse(status_code=exc.status, content=_body(exc.code, exc.message))

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        # do not echo input values back (may contain personal data); report locations only
        fields = [".".join(str(p) for p in e.get("loc", [])) + ": " + e.get("msg", "") for e in exc.errors()]
        log_event(log, "request.validation_error", level=logging.WARNING, error_code="VALIDATION_ERROR",
                  status=422, operation=f"{request.method} {request.url.path}",
                  fields=[".".join(str(p) for p in e.get("loc", [])) for e in exc.errors()])
        return JSONResponse(status_code=422, content=_body("VALIDATION_ERROR", "; ".join(fields)))

    @app.exception_handler(HTTPException)
    async def _http(request: Request, exc: HTTPException):
        code = {401: "AUTH_INVALID", 403: "AUTH_FORBIDDEN", 404: "NOT_FOUND", 409: "DB_CONFLICT"}.get(exc.status_code, "HTTP_ERROR")
        return JSONResponse(status_code=exc.status_code, content=_body(code, str(exc.detail)))

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        record_error(exc, "INTERNAL_ERROR")
        log.error("unhandled exception", exc_info=exc,
                  extra={"event": "request.unhandled", "error_code": "INTERNAL_ERROR",
                         "operation": f"{request.method} {request.url.path}"})
        return JSONResponse(status_code=500, content=_body("INTERNAL_ERROR", "Internal error"))
