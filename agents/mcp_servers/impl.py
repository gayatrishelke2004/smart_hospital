"""Tool implementations shared by the MCP servers and the in-process tool client.

Every tool calls a microservice API with the CALLER's token, so the service enforces the
caller's role and patient scope (an agent never receives data the user could not see).
Agents never call databases directly. Returned data is minimised to what the agent needs.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

from shcommon.errors import ValidationError
from shcommon.resilience import AsyncServiceClient

from ..core.types import Caller

_clients: dict[str, AsyncServiceClient] = {}


def svc(name: str) -> AsyncServiceClient:
    if name not in _clients:
        _clients[name] = AsyncServiceClient(name)
    return _clients[name]


# ---------------- appointment server ----------------
async def search_slots(c: Caller, department: str, date: str, part_of_day: str | None = None) -> list[dict]:
    params = {"date": date, "department": department}
    if part_of_day:
        params["part_of_day"] = part_of_day
    return await svc("appointment").get("/v1/appointments/slots", params=params, token=c.token)


async def book_appointment(c: Caller, slot_id: str, patient_id: str, confirmed: bool, channel: str = "agent") -> dict:
    if not confirmed:
        raise ValidationError("Patient confirmation required")
    return await svc("appointment").post("/v1/appointments", json={"slot_id": slot_id, "patient_id": patient_id, "channel": channel},
                                         token=c.token)


async def reschedule(c: Caller, appointment_id: str, slot_id: str, confirmed: bool) -> dict:
    if not confirmed:
        raise ValidationError("Patient confirmation required")
    return await svc("appointment").request("PUT", f"/v1/appointments/{appointment_id}", json={"slot_id": slot_id}, token=c.token)


async def cancel(c: Caller, appointment_id: str, confirmed: bool) -> dict:
    if not confirmed:
        raise ValidationError("Patient confirmation required")
    return await svc("appointment").post(f"/v1/appointments/{appointment_id}/cancel", token=c.token)


async def list_appointments(c: Caller, patient_id: str) -> list[dict]:
    res = await svc("appointment").get("/v1/appointments", params={"patient_id": patient_id}, token=c.token)
    return [a for a in res["items"] if a["status"] == "booked"]


# ---------------- patient-lite server ----------------
async def get_patient_contact(c: Caller, patient_id: str) -> dict:
    p = await svc("patient").get(f"/v1/patients/{patient_id}", token=c.token)
    return {"patient_id": p["patient_id"], "reminder_channel": p.get("reminder_channel"), "preferred_language": p.get("preferred_language")}


# ---------------- emr-read server ----------------
async def get_vitals(c: Caller, patient_id: str) -> dict:
    return await svc("emr").get(f"/v1/patients/{patient_id}/vitals/latest", token=c.token)


async def get_allergies(c: Caller, patient_id: str) -> list[dict]:
    return await svc("emr").get(f"/v1/patients/{patient_id}/allergies", token=c.token)


async def get_encounter(c: Caller, encounter_id: str) -> dict:
    return await svc("emr").get(f"/v1/encounters/{encounter_id}", token=c.token)


async def get_orders(c: Caller, encounter_id: str) -> list[dict]:
    return (await get_encounter(c, encounter_id))["lab_orders"]


async def get_results(c: Caller, order_id: str) -> dict:
    return await svc("lab").get(f"/v1/lab/orders/{order_id}", token=c.token)


async def create_triage_note(c: Caller, encounter_id: str, text: str) -> dict:
    return await svc("emr").post(f"/v1/encounters/{encounter_id}/notes", json={"kind": "triage", "text": "[AI-suggested, nurse to confirm] " + text},
                                 token=c.token)


async def save_summary_draft(c: Caller, encounter_id: str, kind: str, statements: list[dict]) -> dict:
    return await svc("emr").post(f"/v1/encounters/{encounter_id}/summaries",
                                 json={"kind": kind, "statements": statements, "created_by": "clinical-documentation-agent"}, token=c.token)


async def get_prescription(c: Caller, prescription_id: str) -> dict:
    return await svc("emr").get(f"/v1/prescriptions/{prescription_id}", token=c.token)


# ---------------- lab server ----------------
async def get_result(c: Caller, order_id: str) -> dict:
    return await svc("lab").get(f"/v1/lab/orders/{order_id}", token=c.token)


async def get_reference_range(c: Caller, test_code: str) -> dict:
    return await svc("lab").get(f"/v1/lab/reference-ranges/{test_code}", token=c.token)


async def notify_doctor(c: Caller, alert_id: int, doctor_id: str, order_id: str, test: str) -> dict:
    """L3: page the ordering doctor about a critical value (idempotent per alert)."""
    n = await svc("notification").post("/v1/notifications", json={
        "recipient_type": "staff", "recipient_id": doctor_id or "on-call-doctor", "template": "critical_lab_value",
        "variables": {"order_id": order_id, "test": test, "alert_id": alert_id}, "idempotency_key": f"critical:{alert_id}",
        "priority": "urgent", "channel": "pager"}, token=c.token)
    await svc("lab").post(f"/v1/lab/critical/{alert_id}/sent", token=c.token)
    return {"notification_id": n["notification_id"], "status": n["status"]}


async def save_explanation_draft(c: Caller, order_id: str, text: str) -> dict:
    return await svc("lab").post(f"/v1/lab/orders/{order_id}/explanations", json={"text": text}, token=c.token)


# ---------------- pharmacy server ----------------
async def check_stock(c: Caller, drug_code: str) -> dict:
    d = await svc("pharmacy").get(f"/v1/pharmacy/drugs/{drug_code}", token=c.token)
    return {"code": d["code"], "stock": d["stock"], "reorder_level": d["reorder_level"], "low": d["low"]}


async def get_drug(c: Caller, drug_code: str) -> dict:
    return await svc("pharmacy").get(f"/v1/pharmacy/drugs/{drug_code}", token=c.token)


async def attach_warnings(c: Caller, prescription_id: str, warnings: list[dict]) -> dict:
    return await svc("pharmacy").post(f"/v1/pharmacy/queue/{prescription_id}/warnings", json={"warnings": warnings}, token=c.token)


# ---------------- billing server ----------------
async def get_invoice(c: Caller, invoice_id: str) -> dict:
    return await svc("billing").get(f"/v1/invoices/{invoice_id}", token=c.token)


async def get_charges(c: Caller, patient_id: str) -> list[dict]:
    return await svc("billing").get("/v1/charges", params={"patient_id": patient_id}, token=c.token)


async def precheck_claim(c: Caller, invoice_id: str, documents: list[str], diagnosis_codes: list[str]) -> dict:
    return await svc("billing").post("/v1/claims/precheck", json={"invoice_id": invoice_id, "documents": documents,
                                                                  "diagnosis_codes": diagnosis_codes}, token=c.token)


# ---------------- operations-metrics server ----------------
async def get_occupancy(c: Caller) -> dict:
    return await svc("bed-ward").get("/v1/occupancy", token=c.token)


async def get_waiting_times(c: Caller, day: str | None = None) -> dict:
    return await svc("appointment").get("/v1/appointments-stats", params={"date": day or date.today().isoformat()}, token=c.token)


async def get_stock_alerts(c: Caller) -> list[dict]:
    low = await svc("pharmacy").get("/v1/pharmacy/stock", params={"low_only": "true"}, token=c.token)
    return [{"code": d["code"], "stock": d["stock"], "reorder_level": d["reorder_level"], "source": "pharmacy-service /v1/pharmacy/stock"}
            for d in low]


async def query_metrics(c: Caller, name: str, hours: int = 24) -> dict:
    """Read an aggregate from Log Analytics (Azure Monitor Query) when configured."""
    import os

    ws = os.environ.get("LOG_ANALYTICS_WORKSPACE_ID")
    allowed = {"sh.lab.critical_alerts", "sh.appointments.booked", "sh.appointments.noshow", "sh.opd.wait_ms",
               "sh.lab.turnaround_ms", "sh.events.dead_lettered", "sh.agent.runs"}
    if name not in allowed:
        raise ValidationError("Metric not allowed")
    if not ws:
        return {"name": name, "value": None, "source": "not-configured (set LOG_ANALYTICS_WORKSPACE_ID)"}
    from datetime import timedelta

    from azure.identity.aio import DefaultAzureCredential
    from azure.monitor.query.aio import LogsQueryClient

    kql = f"AppMetrics | where Name == '{name}' | summarize value = sum(Sum), count = sum(ItemCount)"
    async with DefaultAzureCredential() as cred, LogsQueryClient(cred) as client:
        res = await client.query_workspace(ws, kql, timespan=timedelta(hours=hours))
        row = res.tables[0].rows[0] if res.tables and res.tables[0].rows else [None, None]
    return {"name": name, "value": row[0], "count": row[1], "window_hours": hours, "source": f"log-analytics:{kql}"}


ToolFn = Callable[..., Awaitable[Any]]
SERVERS: dict[str, dict[str, ToolFn]] = {
    "appointment": {"search_slots": search_slots, "book_appointment": book_appointment, "reschedule": reschedule,
                    "cancel": cancel, "list_appointments": list_appointments},
    "patient": {"get_patient_contact": get_patient_contact},
    "emr": {"get_vitals": get_vitals, "get_allergies": get_allergies, "get_encounter": get_encounter, "get_orders": get_orders,
            "get_results": get_results, "create_triage_note": create_triage_note, "save_summary_draft": save_summary_draft,
            "get_prescription": get_prescription},
    "lab": {"get_result": get_result, "get_reference_range": get_reference_range, "notify_doctor": notify_doctor,
            "save_explanation_draft": save_explanation_draft},
    "pharmacy": {"check_stock": check_stock, "get_drug": get_drug, "attach_warnings": attach_warnings},
    "billing": {"get_invoice": get_invoice, "get_charges": get_charges, "precheck_claim": precheck_claim},
    "operations": {"query_metrics": query_metrics, "get_occupancy": get_occupancy, "get_waiting_times": get_waiting_times,
                   "get_stock_alerts": get_stock_alerts},
}
TOOL_SERVER = {tool: server for server, tools in SERVERS.items() for tool in tools}
TOOLS: dict[str, ToolFn] = {tool: fn for tools in SERVERS.values() for tool, fn in tools.items()}
