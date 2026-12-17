"""Orchestrator graph (Phase 14): LangGraph with input guardrails, routing, agent call over A2A,
output guardrails, a human-approval interrupt, execution and audit.

    START -> input_guard -(red flag)-> escalate -> audit -> END
                         -(blocked)--------------> audit
                         -> route -(not allowed)-> audit
                                  -> agent -> output_guard -(needs approval)-> [interrupt] approval -> execute -> audit -> END
                                                           -> execute -> audit -> END

The caller's token never enters the checkpointed state; it travels in config["configurable"].
"""
from __future__ import annotations

import os
import uuid
from datetime import timedelta
from typing import Any, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from shcommon.auth import service_token
from shcommon.db import Database, utcnow
from shcommon.logging import get_logger, log_event
from shcommon.privacy import patient_ref
from shcommon.telemetry import M, get_tracer

from ..core.a2a import A2AClient
from ..core.types import AgentRequest, AgentResult, Caller
from ..guardrails import engine
from ..guardrails.policy import AGENT_CALLERS, APPROVER_ROLE
from .actions import Actions
from .models import ApprovalTask

log = get_logger("orchestrator")
audit_log = get_logger("smarthospital.audit")
APPROVAL_TIMEOUT_MIN = int(os.environ.get("APPROVAL_TIMEOUT_MIN", "60"))


class ChatState(TypedDict, total=False):
    request: dict            # AgentRequest without token
    conv_state: dict         # short-term conversation memory (e.g. proposed slots)
    agent: str | None
    red_flag: bool
    blocked: bool
    result: dict | None
    needs_approval: bool
    approval_id: int | None
    decision: dict | None
    executed: dict | None
    run_id: str


def route_for(req: dict) -> str | None:
    if req.get("agent"):
        return req["agent"]
    role, text = req["caller"]["role"], (req.get("message") or "").lower()
    if role == "patient":
        return "billing_insurance" if any(w in text for w in ("bill", "invoice", "charge", "payment", "claim")) else "concierge"
    return {"receptionist": "concierge", "nurse": "triage", "pharmacist": "pharmacy_safety", "billing_officer": "billing_insurance",
            "administrator": "operations", "doctor": "lab_results" if req.get("intent") in ("explain", "result_ready") else "clinical_docs"}.get(role)


class Orchestrator:
    def __init__(self, db: Database, a2a: A2AClient, actions: Actions | None = None, checkpointer: Any = None):
        self.db, self.a2a, self.actions = db, a2a, actions or Actions()
        self.use_checkpointer(checkpointer or MemorySaver())

    def use_checkpointer(self, checkpointer: Any) -> None:
        """MemorySaver locally; AsyncPostgresSaver in Azure (set up in the app lifespan)."""
        self.graph = self._build().compile(checkpointer=checkpointer, interrupt_before=["approval"])

    # ---------- nodes ----------
    async def input_guard(self, s: ChatState) -> dict:
        req = s["request"]
        msg = req.get("message") or ""
        if not msg:
            return {"red_flag": False, "blocked": False}
        g = engine.check_input(msg, "orchestrator", req["caller"]["role"], req["caller"].get("patient_id"),
                               vitals=req.get("context", {}).get("vitals"))
        if g.allowed:
            return {"red_flag": False, "blocked": False}
        status = "escalated" if g.escalate else "blocked"
        res = AgentResult(agent="orchestrator", status=status, message=g.message or "", data={"rule": g.rule, "rules": g.rules,
                          **({"urgency": "emergency", "escalate_to": "nurse"} if g.escalate else {})}, ai_generated=False)
        return {"red_flag": g.escalate, "blocked": not g.escalate, "result": res.model_dump()}

    async def escalate(self, s: ChatState) -> dict:
        try:
            await self.actions.notify_nurse_station(s["run_id"], s["result"]["data"].get("rules", []))
        except Exception:
            log.exception("nurse escalation failed", extra={"event": "escalation.failed"})  # emergency guidance already shown
        return {}

    async def route(self, s: ChatState) -> dict:
        req = s["request"]
        agent = route_for(req)
        role = req["caller"]["role"]
        if not agent or role not in AGENT_CALLERS.get(agent, set()):
            M.agent_guardrail_blocks.add(1, {"agent": agent or "none", "rule": "role_not_allowed"})
            return {"agent": agent, "blocked": True, "result": AgentResult(agent="orchestrator", status="blocked", ai_generated=False,
                                                                            message="This assistant is not available for your role.").model_dump()}
        return {"agent": agent}

    async def call_agent(self, s: ChatState, config: RunnableConfig) -> dict:
        cfg = config["configurable"]
        req = AgentRequest.model_validate({**s["request"], "state": s.get("conv_state") or {}})
        req.caller = Caller(**req.caller.model_dump(), token=cfg.get("token"))
        res = await self.a2a.send(s["agent"], req, service_token("orchestrator"))
        return {"result": res.model_dump(), "conv_state": res.state}

    async def output_guard(self, s: ChatState) -> dict:
        res = AgentResult.model_validate(s["result"])
        g = engine.check_output(res.message, "orchestrator")
        if not g.allowed:
            return {"result": AgentResult(agent=res.agent, status="blocked", message=g.message or "", ai_generated=False).model_dump(),
                    "needs_approval": False}
        if res.status == "needs_approval" and res.approval:
            role = APPROVER_ROLE.get(res.approval.action, res.approval.role)
            with self.db.session() as sess:
                task = ApprovalTask(thread_id=s["run_id"], agent=res.agent, action=res.approval.action, role_required=role,
                                    payload=res.approval.payload, summary=res.approval.summary, status="pending",
                                    patient_ref=patient_ref(s["request"].get("context", {}).get("patient_id")),
                                    requested_by=s["request"]["caller"]["sub"], expires_at=utcnow() + timedelta(minutes=APPROVAL_TIMEOUT_MIN))
                sess.add(task)
                sess.flush()
                approval_id = task.id
            res.data["approval_id"] = approval_id
            return {"needs_approval": True, "approval_id": approval_id, "result": res.model_dump()}
        return {"needs_approval": False}

    async def approval(self, s: ChatState) -> dict:
        return {}  # the graph is interrupted BEFORE this node; resuming means a decision was recorded

    async def execute(self, s: ChatState, config: RunnableConfig) -> dict:
        if not s.get("needs_approval"):
            return {}
        d = s.get("decision") or {}
        if d.get("outcome") == "expired":
            return {"executed": {"status": "expired"}}
        res = AgentResult.model_validate(s["result"])
        out = await self.actions.execute(res.approval.action, res.approval.payload, bool(d.get("approve")),
                                         config["configurable"]["token"], d.get("edits"))
        return {"executed": out}

    async def audit(self, s: ChatState) -> dict:
        res = s.get("result") or {}
        req = s["request"]
        log_event(audit_log, "orchestrator.run", audit=True, agent=s.get("agent") or "orchestrator", status=res.get("status"),
                  user_role=req["caller"]["role"], patient_ref=patient_ref(req.get("context", {}).get("patient_id") or req["caller"].get("patient_id")),
                  approval_id=s.get("approval_id"), outcome=(s.get("decision") or {}).get("outcome"))
        return {}

    def _build(self) -> StateGraph:
        g = StateGraph(ChatState)
        for name, fn in [("input_guard", self.input_guard), ("escalate", self.escalate), ("route", self.route), ("agent", self.call_agent),
                         ("output_guard", self.output_guard), ("approval", self.approval), ("execute", self.execute), ("audit", self.audit)]:
            g.add_node(name, fn)
        g.add_edge(START, "input_guard")
        g.add_conditional_edges("input_guard", lambda s: "escalate" if s.get("red_flag") else ("audit" if s.get("blocked") else "route"),
                                {"escalate": "escalate", "audit": "audit", "route": "route"})
        g.add_edge("escalate", "audit")
        g.add_conditional_edges("route", lambda s: "audit" if s.get("blocked") else "agent", {"audit": "audit", "agent": "agent"})
        g.add_edge("agent", "output_guard")
        g.add_conditional_edges("output_guard", lambda s: "approval" if s.get("needs_approval") else "execute",
                                {"approval": "approval", "execute": "execute"})
        g.add_edge("approval", "execute")
        g.add_edge("execute", "audit")
        g.add_edge("audit", END)
        return g

    # ---------- API used by the service ----------
    async def run(self, request: AgentRequest, thread_id: str | None = None) -> tuple[str, AgentResult]:
        thread_id = thread_id or request.conversation_id or uuid.uuid4().hex
        cfg = {"configurable": {"thread_id": thread_id, "token": request.caller.token}}
        snapshot = await self.graph.aget_state(cfg)
        if snapshot.next:  # a paused approval on this thread
            from shcommon.errors import ConflictError
            raise ConflictError("This conversation is waiting for an approval decision")
        body = request.model_dump(mode="json", exclude={"state"})
        out = await self.graph.ainvoke({"request": body, "run_id": thread_id, "decision": None, "approval_id": None,
                                        "needs_approval": False, "executed": None, "result": None, "blocked": False, "red_flag": False,
                                        "agent": None}, cfg)
        return thread_id, AgentResult.model_validate(out["result"])

    async def decide(self, task: ApprovalTask, approve: bool | None, approver: Caller, edits: dict | None, outcome: str) -> dict:
        cfg = {"configurable": {"thread_id": task.thread_id, "token": approver.token}}
        waited_ms = (utcnow() - task.requested_at).total_seconds() * 1000
        with get_tracer().start_as_current_span("approval.wait") as span:
            span.set_attribute("agent", task.agent)
            span.set_attribute("role", task.role_required)
            span.set_attribute("outcome", outcome)
            span.set_attribute("wait_ms", round(waited_ms))
            await self.graph.aupdate_state(cfg, {"decision": {"approve": approve, "by": approver.sub, "edits": edits, "outcome": outcome}})
            out = await self.graph.ainvoke(None, cfg)
        M.agent_approvals.add(1, {"agent": task.agent, "outcome": outcome})
        M.agent_approval_wait_ms.record(waited_ms, {"agent": task.agent})
        return out.get("executed") or {}

