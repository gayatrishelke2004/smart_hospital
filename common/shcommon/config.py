"""Configuration loader. Every value comes from environment variables (Appendix B).

In Azure, secrets (DATABASE_URL, APPLICATIONINSIGHTS_CONNECTION_STRING, JWT_SECRET,
PATIENT_REF_HMAC_KEY) are Key Vault references surfaced to the container as secretref env vars.
"""
from __future__ import annotations

import os
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    service_name: str = "service"
    log_level: str = "INFO"
    environment: str = "dev"

    # data
    database_url: str = "sqlite:///./local.db"

    # messaging: memory (tests) | redis (local docker) | servicebus (Azure)
    bus_backend: str = "memory"
    redis_url: str = "redis://localhost:6379/0"
    servicebus_namespace: str | None = None  # e.g. sb-smarthosp123.servicebus.windows.net (managed identity)
    servicebus_connection_string: str | None = None  # only for the local emulator
    subscription_name: str | None = None  # defaults to service_name
    max_delivery_count: int = 5
    outbox_relay_interval_s: float = 1.0
    start_background_workers: bool = True

    # auth
    jwt_issuer: str = "smarthospital-identity"
    jwt_audience: str = "smarthospital-api"
    jwt_secret: str = "dev-only-secret-change-me-0123456789abcdef"  # HS256 for dev; Key Vault in Azure
    jwt_ttl_minutes: int = 15

    # telemetry
    applicationinsights_connection_string: str | None = None
    otel_exporter_otlp_endpoint: str | None = None

    # privacy
    patient_ref_hmac_key: str = "dev-only-hmac-key"

    # resilience
    http_timeout_s: float = 5.0
    http_retries: int = 3
    breaker_failure_threshold: int = 5
    breaker_reset_s: float = 30.0

    @property
    def subscription(self) -> str:
        return self.subscription_name or self.service_name


@lru_cache
def get_settings() -> Settings:
    return Settings()


def service_url(name: str) -> str:
    """Internal URL of another service, e.g. service_url('doctor-staff').

    Reads <NAME>_SERVICE_URL (DOCTOR_STAFF_SERVICE_URL); default is the internal
    Container Apps / docker-compose DNS name.
    """
    key = name.upper().replace("-", "_") + "_SERVICE_URL"
    return os.environ.get(key, f"http://{name}-service:8000")
