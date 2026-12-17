"""Orchestrator service: chat entry point, approval queue, workflows (chains), event-driven
agent runs, and consented long-term preferences.

    uvicorn agents.orchestrator.app:app --port 8000
"""
from __future__ import annotations

import asyncio
import os
import uuid
from contextlib import asynccontextmanager
from typing import Any

os.environ.setdefault("SERVICE_NAME", "orchestrator")

from fastapi import APIRouter, Depends, FastAPI  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402
from shcommon.app_factory import ServiceRuntime  # noqa: E402
from shcommon.auth import User, require_role, service_token  # noqa: E402
from shcommon.bus import EventBus  # noqa: E402
from shcommon.db import utcnow  # noqa: E402
from shcommon.errors import AuthForbiddenError, ConflictError, NotFoundError, ValidationError  # noqa: E402
from shcommon.logging import get_logger, log_event  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from ..core.a2a import A2AClient  # noqa: E402
from ..core.types import AgentRequest, Caller  # noqa: E402
from .actions import Actions  # noqa: E402
from .graph import Orchestrator  # noqa: E402
from .models import ApprovalTask, Base, Conversation, Preference  # noqa: E402

log = get_logger("orchestrator")
ANY = ("patient", "receptionist", "doctor", "nurse", "lab_technician", "pharmacist", "billing_officer", "administrator")


class ChatIn(BaseModel):
    message: str = Field("", max_length=4000)
    conversation_id: str | None = Field(None, max_length=64)
    agent: str | None = None
    intent: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)


class DecisionIn(BaseModel):
    approve: bool
    reason: str | None = Field(None, max_length=300)
    edits: dict[str, Any] | None = None


class DischargeIn(BaseModel):
    patient_id: str
    encounter_id: str
    invoice_id: str | None = None
    documents: list[str] = Field(default_factory=list)
    diagnosis_codes: list[str] = Field(default_factory=list)


class PreferenceIn(BaseModel):
    consent: bool
    language: str | None = Field(None, max_length=10)
    reminder_channel: str | None = Field(None, pattern="^(sms|email)$")


def caller_of(user: User) -> Caller:
    return Caller(sub=user.sub, role=user.role, patient_id=user.patient_id, staff_id=user.staff_id, token=user.token)


def approval_dict(t: ApprovalTask) -> dict:
    return {"approval_id": t.id, "agent": t.agent, "action": t.action, "role_required": t.role_required, "summary": t.summary,
            "payload": t.payload, "status": t.status, "requested_at": t.requested_at.isoformat(), "expires_at": t.expires_at.isoformat(),
            "decided_by": t.decided_by, "reason": t.reason, "result": t.result}


def build(rt: ServiceRuntime, orch: Orchestrator) -> APIRouter:
    r = APIRouter(prefix="/v1", tags=["orchestrator"])

    @r.post("/chat")
    async def chat(body: ChatIn, user: User = Depends(require_role(*ANY))) -> dict:
        cid = body.conversation_id or uuid.uuid4().hex
        with rt.db.session() as s:  # only the owner may continue a conversation
            conv = s.get(Conversation, cid)
            if conv and conv.owner_sub != user.sub:
                raise AuthForbiddenError("Not your conversation")
            if not conv:
                s.add(Conversation(id=cid, owner_sub=user.sub, agent=body.agent))
        req = AgentRequest(agent=body.agent, intent=body.intent, message=body.message, conversation_id=cid,
                           caller=caller_of(user), context=body.context)
        thread, res = await orch.run(req, cid)
        return {"conversation_id": thread, "result": res.model_dump()}

    @r.get("/approvals")
    def approvals(status: str = "pending", user: User = Depends(require_role("doctor", "billing_officer", "pharmacist", "administrator")),
                  s: Session = Depends(rt.session())) -> list[dict]:
        q = select(ApprovalTask).where(ApprovalTask.status == status).order_by(ApprovalTask.requested_at)
        if user.role != "administrator":
            q = q.where(ApprovalTask.role_required == user.role)
        return [approval_dict(t) for t in s.execute(q.limit(100)).scalars()]

    @r.get("/approvals/{aid}")
    def approval(aid: int, user: User = Depends(require_role("doctor", "billing_officer", "pharmacist", "administrator")),
                 s: Session = Depends(rt.session())) -> dict:
        t = s.get(ApprovalTask, aid)
        if not t:
            raise NotFoundError("Approval not found")
        return approval_dict(t)

    @r.post("/approvals/{aid}/decision")
    async def decide(aid: int, body: DecisionIn, user: User = Depends(require_role("doctor", "billing_officer", "pharmacist"))) -> dict:
        with rt.db.session() as s:
            t = s.get(ApprovalTask, aid)
            if not t:
                raise NotFoundError("Approval not found")
            if t.role_required != user.role:
                raise AuthForbiddenError(f"This approval requires role {t.role_required}")
            if t.status != "pending":
                raise ConflictError(f"Approval already {t.status}")
            if not body.approve and not body.reason:
                raise ValidationError("A reason is required to reject")
            t.status = "approved" if body.approve else "rejected"
            t.decided_by, t.decided_at, t.reason = user.sub, utcnow(), body.reason
            s.flush()
            s.expunge(t)
        result = await orch.decide(t, body.approve, caller_of(user), body.edits, t.status)
        with rt.db.session() as s:
            s.get(ApprovalTask, aid).result = result
        log_event(log, "approval.decided", approval_id=aid, outcome=t.status, user_role=user.role, agent=t.agent, audit=True)
        return {"approval_id": aid, "status": t.status, "result": result}

    @r.post("/workflows/discharge")
    async def discharge(body: DischargeIn, user: User = Depends(require_role("doctor"))) -> dict:
        """Sequential chain: Clinical Documentation -> Billing pre-check -> Notification."""
        steps = []
        _, docs = await orch.run(AgentRequest(caller=caller_of(user), agent="clinical_docs", intent="discharge_summary",
                                              context={"encounter_id": body.encounter_id, "kind": "discharge", "patient_id": body.patient_id}),
                                 f"wf-dis-docs-{uuid.uuid4().hex[:8]}")
        steps.append({"step": "clinical_docs", "result": docs.model_dump()})
        if body.invoice_id:
            billing_caller = Caller(sub=user.sub, role="system", token=service_token("orchestrator"))
            bill_req = AgentRequest(caller=billing_caller, agent="billing_insurance", intent="precheck",
                                    context={"invoice_id": body.invoice_id, "documents": body.documents,
                                             "diagnosis_codes": body.diagnosis_codes, "patient_id": body.patient_id})
            bill = await orch.a2a.send("billing_insurance", bill_req, service_token("orchestrator"))
            steps.append({"step": "billing_precheck", "result": bill.model_dump()})
        note = await orch.actions.notify_patient(
            body.patient_id, f"discharge:{body.encounter_id}",
            "Your discharge is being prepared. Your summary and bill explanation will appear in the patient portal once reviewed.")
        steps.append({"step": "notification", "result": note})
        return {"workflow": "discharge", "steps": steps}

    @r.post("/workflows/ops-brief")
    async def ops_brief(user: User = Depends(require_role("administrator"))) -> dict:
        """The Operations Agent fans out to its data sources in parallel."""
        _, res = await orch.run(AgentRequest(caller=caller_of(user), agent="operations", intent="daily_brief"), f"wf-ops-{uuid.uuid4().hex[:8]}")
        return res.model_dump()

    @r.get("/memory/preferences")
    def get_pref(user: User = Depends(require_role("patient")), s: Session = Depends(rt.session())) -> dict:
        p = s.get(Preference, user.patient_id)
        return {"consent": bool(p and p.consent), "language": p.language if p and p.consent else None,
                "reminder_channel": p.reminder_channel if p and p.consent else None}

    @r.put("/memory/preferences")
    def put_pref(body: PreferenceIn, user: User = Depends(require_role("patient")), s: Session = Depends(rt.session())) -> dict:
        p = s.get(Preference, user.patient_id) or Preference(patient_id=user.patient_id)
        p.consent = body.consent
        p.language, p.reminder_channel = (body.language, body.reminder_channel) if body.consent else (None, None)  # no consent -> keep nothing
        p.updated_at = utcnow()
        s.merge(p)
        return {"consent": p.consent, "language": p.language, "reminder_channel": p.reminder_channel}

    @r.get("/agents")
    async def agents(user: User = Depends(require_role(*ANY, "sre"))) -> list[dict]:
        from ..core.registry import AGENTS
        out = []
        for name, cls in AGENTS.items():
            card = await orch.a2a.discover(name) if orch.a2a.url_for(name) else cls().card("in-process")
            out.append(card)
        return out

    return r


def register_event_triggers(rt: ServiceRuntime, orch: Orchestrator) -> None:
    """Event-driven agent runs with the orchestrator's service identity."""
    system = Caller(sub="svc:orchestrator", role="system")

    def run_sync(agent: str, intent: str, context: dict, event_id: str) -> None:
        req = AgentRequest(agent=agent, intent=intent, caller=system.model_copy(update={"token": service_token("orchestrator")}),
                           context=context)
        asyncio.run(orch.run(req, f"evt-{event_id}"))

    @rt.consumer.on("CriticalLabValueDetected", "lab-events")
    def _critical(s, env):
        d = env.data
        run_sync("lab_results", "critical", {"order_id": d["order_id"], "alert_id": d["alert_id"], "doctor_id": d.get("doctor_id"),
                                             "test": d["test"], "patient_id": d.get("patient_id")}, env.event_id)

    @rt.consumer.on("LabResultReady", "lab-events")
    def _ready(s, env):
        d = env.data
        if d.get("abnormal"):
            run_sync("lab_results", "result_ready", {"order_id": d["order_id"], "patient_id": d.get("patient_id")}, env.event_id)

    @rt.consumer.on("PrescriptionIssued", "emr-events")
    def _rx(s, env):
        run_sync("pharmacy_safety", "check_prescription", {"prescription_id": env.data["prescription_id"],
                                                           "patient_id": env.data.get("patient_id")}, env.event_id)


def expire_approvals(rt: ServiceRuntime, orch: Orchestrator) -> int:
    n = 0
    with rt.db.session() as s:
        due = s.execute(select(ApprovalTask).where(ApprovalTask.status == "pending", ApprovalTask.expires_at < utcnow())).scalars().all()
        for t in due:
            t.status = "expired"
            s.execute(rt.db.infra.failed_work.insert().values(kind="approval", reference=str(t.id), error_code="APPROVAL_EXPIRED",
                                                              payload={"agent": t.agent, "role": t.role_required}, resolved=False, created_at=utcnow()))
            log_event(log, "approval.expired", level=40, approval_id=t.id, agent=t.agent, role=t.role_required, error_code="APPROVAL_EXPIRED")
        s.flush()
        for t in due:
            s.expunge(t)
    for t in due:
        asyncio.run(orch.decide(t, None, Caller(sub="svc:orchestrator", role="system", token=service_token("orchestrator")), None, "expired"))
        n += 1
    return n


def create_app(database_url: str | None = None, bus: EventBus | None = None, start_workers: bool | None = None,
               a2a: A2AClient | None = None, actions: Actions | None = None) -> FastAPI:
    rt = ServiceRuntime("orchestrator", Base, database_url, bus, start_workers)
    if a2a is None:
        from ..core.registry import build_all
        a2a = A2AClient(local_agents=build_all())  # agents without an A2A_<NAME>_URL run in-process
    orch = Orchestrator(rt.db, a2a, actions)
    register_event_triggers(rt, orch)
    rt.add_loop("approval-expiry", lambda: expire_approvals(rt, orch), 60.0)
    app = rt.build_app([build(rt, orch)], description="Agent orchestrator: guardrails, routing, A2A, approvals, workflows")
    app.state.orchestrator = orch

    if os.environ.get("CHECKPOINT_DB_URL"):
        inner = app.router.lifespan_context

        @asynccontextmanager
        async def lifespan(a: FastAPI):
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver  # pip install langgraph-checkpoint-postgres

            async with AsyncPostgresSaver.from_conn_string(os.environ["CHECKPOINT_DB_URL"]) as saver:
                await saver.setup()
                orch.use_checkpointer(saver)
                async with inner(a):
                    yield

        app.router.lifespan_context = lifespan
    return app


app = create_app() if os.environ.get("SH_SKIP_MODULE_APP") != "1" else None
