"""OpenTelemetry set-up and the custom metric catalogue (section 7.3).

- Azure: APPLICATIONINSIGHTS_CONNECTION_STRING set -> azure-monitor-opentelemetry distro
  (traces, metrics, logs; service name becomes the cloud role name).
- Local docker: OTEL_EXPORTER_OTLP_ENDPOINT set -> OTLP exporters to the collector.
- Tests: plain SDK providers without exporters (trace ids still generated).

Metric dimensions are low-cardinality only. Never use patient ids or names as dimensions.
"""
from __future__ import annotations

import os
from typing import Any

from opentelemetry import metrics, propagate, trace

from .logging import get_logger

_configured = False
log = get_logger("telemetry")


def setup_telemetry(service_name: str, app: Any = None) -> None:
    global _configured
    os.environ.setdefault("OTEL_SERVICE_NAME", service_name)
    if _configured:
        _instrument_app(app)
        return
    conn = os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING")
    otlp = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
    try:
        if conn:
            from azure.monitor.opentelemetry import configure_azure_monitor

            # logger_name limits log export to our structured loggers (no third-party noise)
            configure_azure_monitor(connection_string=conn, logger_name="smarthospital")
        elif otlp:
            _setup_otlp(service_name, otlp)
        else:
            _setup_sdk_only(service_name)
    except Exception:  # telemetry must never stop the service from starting
        log.exception("telemetry.setup_failed", extra={"event": "telemetry.setup_failed"})
        _setup_sdk_only(service_name)
    _configured = True
    _instrument_libraries()
    _instrument_app(app)


def _setup_sdk_only(service_name: str) -> None:
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider

    res = Resource.create({"service.name": service_name})
    if not isinstance(trace.get_tracer_provider(), TracerProvider):
        trace.set_tracer_provider(TracerProvider(resource=res))
    try:
        metrics.set_meter_provider(MeterProvider(resource=res))
    except Exception:
        pass


def _setup_otlp(service_name: str, endpoint: str) -> None:
    from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    res = Resource.create({"service.name": service_name})
    tp = TracerProvider(resource=res)
    tp.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=True)))
    trace.set_tracer_provider(tp)
    reader = PeriodicExportingMetricReader(OTLPMetricExporter(endpoint=endpoint, insecure=True))
    metrics.set_meter_provider(MeterProvider(resource=res, metric_readers=[reader]))


def _instrument_libraries() -> None:
    for mod, cls in (
        ("opentelemetry.instrumentation.httpx", "HTTPXClientInstrumentor"),
        ("opentelemetry.instrumentation.sqlalchemy", "SQLAlchemyInstrumentor"),
    ):
        try:
            m = __import__(mod, fromlist=[cls])
            getattr(m, cls)().instrument()
        except Exception:
            pass


def _instrument_app(app: Any) -> None:
    if app is None:
        return
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app, excluded_urls="health,ready")
    except Exception:
        pass


tracer = trace.get_tracer("smarthospital")


def get_tracer():
    return trace.get_tracer("smarthospital")


def current_traceparent() -> str | None:
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    return carrier.get("traceparent")


def context_from_traceparent(traceparent: str | None):
    if not traceparent:
        return None
    return propagate.extract({"traceparent": traceparent})


class _Metrics:
    """Lazily created instruments so they bind to the configured MeterProvider."""

    COUNTERS = {
        "appointments_booked": "sh.appointments.booked",
        "appointments_noshow": "sh.appointments.noshow",
        "lab_critical_alerts": "sh.lab.critical_alerts",
        "prescriptions_issued": "sh.prescriptions.issued",
        "pharmacy_stock_low": "sh.pharmacy.stock_low",
        "invoices_generated": "sh.invoices.generated",
        "events_published": "sh.events.published",
        "events_consumed": "sh.events.consumed",
        "events_dead_lettered": "sh.events.dead_lettered",
        "agent_runs": "sh.agent.runs",
        "agent_guardrail_blocks": "sh.agent.guardrail_blocks",
        "agent_approvals": "sh.agent.approvals",
        "llm_tokens": "sh.llm.tokens",
        "llm_errors": "sh.llm.errors",
        "auth_failures": "sh.auth.failures",
    }
    HISTOGRAMS = {
        "opd_wait_ms": "sh.opd.wait_ms",
        "lab_turnaround_ms": "sh.lab.turnaround_ms",
        "events_latency_ms": "sh.events.latency_ms",
        "agent_duration_ms": "sh.agent.duration_ms",
        "agent_approval_wait_ms": "sh.agent.approval_wait_ms",
    }
    GAUGES = {"beds_occupancy_ratio": "sh.beds.occupancy_ratio"}

    def __init__(self) -> None:
        self._cache: dict[str, Any] = {}

    def __getattr__(self, attr: str) -> Any:
        if attr.startswith("_"):
            raise AttributeError(attr)
        if attr in self._cache:
            return self._cache[attr]
        meter = metrics.get_meter("smarthospital")
        if attr in self.COUNTERS:
            inst = meter.create_counter(self.COUNTERS[attr])
        elif attr in self.HISTOGRAMS:
            inst = meter.create_histogram(self.HISTOGRAMS[attr], unit="ms")
        elif attr in self.GAUGES:
            inst = meter.create_gauge(self.GAUGES[attr]) if hasattr(meter, "create_gauge") else meter.create_up_down_counter(self.GAUGES[attr])
        else:
            raise AttributeError(attr)
        self._cache[attr] = inst
        return inst


M = _Metrics()
