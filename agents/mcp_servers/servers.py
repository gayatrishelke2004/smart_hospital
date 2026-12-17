"""MCP servers (Phase 12 step 1): one curated server per service, typed tool inputs.

The caller's identity arrives as the HTTP Authorization header of the MCP request and is
forwarded to the service. Run all servers in one process (mounted under /<server>/mcp):

    uvicorn agents.mcp_servers.servers:app --port 8000

or a single server:  python -m agents.mcp_servers.servers appointment
"""
from __future__ import annotations

import contextlib
import os
import sys

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from shcommon.auth import decode_token
from shcommon.context import set_correlation_id
from shcommon.errors import AuthInvalidError
from shcommon.telemetry import context_from_traceparent, get_tracer, setup_telemetry

from ..core.types import Caller
from . import impl

os.environ.setdefault("SERVICE_NAME", "mcp-servers")


def caller_from(ctx: Context) -> Caller:
    req = getattr(ctx.request_context, "request", None)
    headers = getattr(req, "headers", {}) or {}
    auth = headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise AuthInvalidError("MCP call without caller token")
    token = auth.split(" ", 1)[1]
    u = decode_token(token)
    set_correlation_id(headers.get("x-correlation-id"))
    return Caller(sub=u.sub, role=u.role, patient_id=u.patient_id, staff_id=u.staff_id, token=token)


async def _run(ctx: Context, tool: str, **kwargs):
    caller = caller_from(ctx)
    req = getattr(ctx.request_context, "request", None)
    parent = context_from_traceparent((getattr(req, "headers", {}) or {}).get("traceparent"))
    with get_tracer().start_as_current_span("tool.call", context=parent) as span:
        span.set_attribute("tool", tool)
        span.set_attribute("server", impl.TOOL_SERVER[tool])
        span.set_attribute("role", caller.role)
        return await impl.TOOLS[tool](caller, **kwargs)


def transport_security() -> TransportSecuritySettings:
    """DNS-rebinding protection with the hosts this server is reached by (internal ingress only).

    MCP_ALLOWED_HOSTS: comma-separated Host header values, e.g. "mcp-servers,mcp-servers:8000".
    """
    hosts = [h.strip() for h in os.environ.get("MCP_ALLOWED_HOSTS", "mcp-servers,mcp-servers:*").split(",") if h.strip()]
    hosts += ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts,
                                     allowed_origins=[f"http://{h}" for h in hosts])


def build_servers() -> dict[str, FastMCP]:
    sec = transport_security()
    s = {name: FastMCP(f"{name}-mcp", stateless_http=True, json_response=True, streamable_http_path="/mcp", transport_security=sec)
         for name in impl.SERVERS}

    # appointment
    @s["appointment"].tool()
    async def search_slots(department: str, date: str, ctx: Context, part_of_day: str | None = None) -> list[dict]:
        """Return free appointment slots for a department on a date (YYYY-MM-DD); part_of_day: morning|afternoon."""
        return await _run(ctx, "search_slots", department=department, date=date, part_of_day=part_of_day)

    @s["appointment"].tool()
    async def book_appointment(slot_id: str, patient_id: str, confirmed: bool, ctx: Context) -> dict:
        """Book a slot. Only allowed when the patient has explicitly confirmed (confirmed=true)."""
        return await _run(ctx, "book_appointment", slot_id=slot_id, patient_id=patient_id, confirmed=confirmed)

    @s["appointment"].tool()
    async def reschedule(appointment_id: str, slot_id: str, confirmed: bool, ctx: Context) -> dict:
        """Move an appointment to another free slot after explicit confirmation."""
        return await _run(ctx, "reschedule", appointment_id=appointment_id, slot_id=slot_id, confirmed=confirmed)

    @s["appointment"].tool()
    async def cancel(appointment_id: str, confirmed: bool, ctx: Context) -> dict:
        """Cancel an appointment after explicit confirmation."""
        return await _run(ctx, "cancel", appointment_id=appointment_id, confirmed=confirmed)

    @s["appointment"].tool()
    async def list_appointments(patient_id: str, ctx: Context) -> list[dict]:
        """Upcoming booked appointments of a patient (caller must be allowed to see them)."""
        return await _run(ctx, "list_appointments", patient_id=patient_id)

    # patient-lite
    @s["patient"].tool()
    async def get_patient_contact(patient_id: str, ctx: Context) -> dict:
        """Preferred reminder channel and language only (no phone numbers or addresses)."""
        return await _run(ctx, "get_patient_contact", patient_id=patient_id)

    # emr-read (+ two draft/annotation writes)
    @s["emr"].tool()
    async def get_vitals(patient_id: str, ctx: Context) -> dict:
        """Latest vital signs of a patient."""
        return await _run(ctx, "get_vitals", patient_id=patient_id)

    @s["emr"].tool()
    async def get_allergies(patient_id: str, ctx: Context) -> list[dict]:
        """Recorded allergies of a patient."""
        return await _run(ctx, "get_allergies", patient_id=patient_id)

    @s["emr"].tool()
    async def get_encounter(encounter_id: str, ctx: Context) -> dict:
        """Full encounter record; every item carries a source reference."""
        return await _run(ctx, "get_encounter", encounter_id=encounter_id)

    @s["emr"].tool()
    async def get_orders(encounter_id: str, ctx: Context) -> list[dict]:
        """Lab orders of an encounter."""
        return await _run(ctx, "get_orders", encounter_id=encounter_id)

    @s["emr"].tool()
    async def get_results(order_id: str, ctx: Context) -> dict:
        """Results of a lab order with flags and reference ranges."""
        return await _run(ctx, "get_results", order_id=order_id)

    @s["emr"].tool()
    async def create_triage_note(encounter_id: str, text: str, ctx: Context) -> dict:
        """Record an AI-suggested triage note (labelled; a nurse confirms)."""
        return await _run(ctx, "create_triage_note", encounter_id=encounter_id, text=text)

    @s["emr"].tool()
    async def save_summary_draft(encounter_id: str, kind: str, statements: list[dict], ctx: Context) -> dict:
        """Save an encounter/discharge summary as DRAFT. Each statement must carry a source."""
        return await _run(ctx, "save_summary_draft", encounter_id=encounter_id, kind=kind, statements=statements)

    @s["emr"].tool()
    async def get_prescription(prescription_id: str, ctx: Context) -> dict:
        """Prescription items."""
        return await _run(ctx, "get_prescription", prescription_id=prescription_id)

    # lab
    @s["lab"].tool()
    async def get_result(order_id: str, ctx: Context) -> dict:
        """Lab order with results and flags."""
        return await _run(ctx, "get_result", order_id=order_id)

    @s["lab"].tool()
    async def get_reference_range(test_code: str, ctx: Context) -> dict:
        """Reference and critical range for a test code."""
        return await _run(ctx, "get_reference_range", test_code=test_code)

    @s["lab"].tool()
    async def notify_doctor(alert_id: int, doctor_id: str, order_id: str, test: str, ctx: Context) -> dict:
        """Page the ordering doctor about a critical value (idempotent per alert)."""
        return await _run(ctx, "notify_doctor", alert_id=alert_id, doctor_id=doctor_id, order_id=order_id, test=test)

    @s["lab"].tool()
    async def save_explanation_draft(order_id: str, text: str, ctx: Context) -> dict:
        """Save a patient-friendly explanation as DRAFT (a doctor releases it)."""
        return await _run(ctx, "save_explanation_draft", order_id=order_id, text=text)

    # pharmacy
    @s["pharmacy"].tool()
    async def check_stock(drug_code: str, ctx: Context) -> dict:
        """Stock level and reorder status of a drug."""
        return await _run(ctx, "check_stock", drug_code=drug_code)

    @s["pharmacy"].tool()
    async def get_drug(drug_code: str, ctx: Context) -> dict:
        """Drug class, strength and maximum daily dose."""
        return await _run(ctx, "get_drug", drug_code=drug_code)

    @s["pharmacy"].tool()
    async def attach_warnings(prescription_id: str, warnings: list[dict], ctx: Context) -> dict:
        """Attach safety warnings (with sources) to a prescription in the pharmacist queue."""
        return await _run(ctx, "attach_warnings", prescription_id=prescription_id, warnings=warnings)

    # billing
    @s["billing"].tool()
    async def get_invoice(invoice_id: str, ctx: Context) -> dict:
        """Itemised invoice."""
        return await _run(ctx, "get_invoice", invoice_id=invoice_id)

    @s["billing"].tool()
    async def get_charges(patient_id: str, ctx: Context) -> list[dict]:
        """Open (not yet invoiced) charges of a patient."""
        return await _run(ctx, "get_charges", patient_id=patient_id)

    @s["billing"].tool()
    async def precheck_claim(invoice_id: str, documents: list[str], diagnosis_codes: list[str], ctx: Context) -> dict:
        """Run the deterministic claim pre-check rules and return findings."""
        return await _run(ctx, "precheck_claim", invoice_id=invoice_id, documents=documents, diagnosis_codes=diagnosis_codes)

    # operations-metrics
    @s["operations"].tool()
    async def query_metrics(name: str, ctx: Context, hours: int = 24) -> dict:
        """Aggregate of an allow-listed custom metric from Log Analytics."""
        return await _run(ctx, "query_metrics", name=name, hours=hours)

    @s["operations"].tool()
    async def get_occupancy(ctx: Context) -> dict:
        """Bed occupancy by ward."""
        return await _run(ctx, "get_occupancy")

    @s["operations"].tool()
    async def get_waiting_times(ctx: Context, day: str | None = None) -> dict:
        """Bookings, no-shows and average OPD wait by department for a day."""
        return await _run(ctx, "get_waiting_times", day=day)

    @s["operations"].tool()
    async def get_stock_alerts(ctx: Context) -> list[dict]:
        """Drugs at or below reorder level."""
        return await _run(ctx, "get_stock_alerts")

    return s


SERVERS = build_servers()


def create_app():
    """One Starlette app hosting every MCP server at /<name>/mcp, plus /health."""
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse
    from starlette.routing import Mount, Route

    @contextlib.asynccontextmanager
    async def lifespan(app):
        async with contextlib.AsyncExitStack() as stack:
            for srv in SERVERS.values():
                await stack.enter_async_context(srv.session_manager.run())
            yield

    routes = [Route("/health", lambda r: JSONResponse({"status": "ok", "service": "mcp-servers"}))]
    routes += [Mount(f"/{name}", app=srv.streamable_http_app()) for name, srv in SERVERS.items()]
    application = Starlette(routes=routes, lifespan=lifespan)
    setup_telemetry("mcp-servers")
    return application


app = create_app() if os.environ.get("SH_SKIP_MODULE_APP") != "1" else None

if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else "appointment"
    srv = SERVERS[name]
    srv.settings.host, srv.settings.port = "0.0.0.0", int(os.environ.get("PORT", "8000"))
    srv.run(transport="streamable-http")
