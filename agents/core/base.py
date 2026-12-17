"""Base agent: telemetry (agent.run span, sh.agent.* metrics), input/output guardrails,
tool allow-list, audit logging and a uniform AgentResult for every agent (Phase 12 step 5)."""
from __future__ import annotations

import time
from typing import Any

from shcommon.errors import AppError, LLMRateLimitError, LLMTimeoutError
from shcommon.logging import get_logger, log_event
from shcommon.privacy import patient_ref
from shcommon.telemetry import M, get_tracer

from ..guardrails import engine
from ..guardrails.policy import AI_DISCLAIMER
from .llm import LLM
from .tools import ToolClient, default_tool_client
from .types import AgentRequest, AgentResult

log = get_logger("agent")
audit_log = get_logger("smarthospital.audit")


class BaseAgent:
    name = "base"
    description = ""
    skills: list[dict[str, str]] = []
    check_red_flags = False  # triage-style agents run the red-flag rules on input
    output_check = True

    def __init__(self, tools: ToolClient | None = None, llm: LLM | None = None):
        self.tools = tools or default_tool_client()
        self.llm = llm or LLM(self.name)

    async def tool(self, req: AgentRequest, tool_name: str, result: AgentResult | None = None, /, **args: Any) -> Any:
        if result is not None:
            result.tool_calls.append(tool_name)
        return await self.tools.call(self.name, tool_name, args, req.caller)

    async def run(self, req: AgentRequest) -> AgentResult:
        start = time.perf_counter()
        with get_tracer().start_as_current_span("agent.run") as span:
            span.set_attribute("agent", self.name)
            span.set_attribute("intent", req.intent or "")
            status = "ok"
            try:
                if req.message:
                    g = engine.check_input(req.message, self.name, req.caller.role, req.caller.patient_id,
                                           vitals=req.context.get("vitals"), red_flag_check=self.check_red_flags)
                    if not g.allowed:
                        status = "blocked"
                        res = await self.on_input_blocked(req, g)
                        return res
                res = await self._run(req)
                if self.output_check and res.message:
                    og = engine.check_output(res.message, self.name)
                    if not og.allowed:
                        status = "blocked"
                        return AgentResult(agent=self.name, status="blocked", message=og.message or "", data={"rule": og.rule})
                if res.ai_generated and not res.disclaimer and res.status in ("ok", "needs_approval"):
                    res.disclaimer = AI_DISCLAIMER
                status = {"blocked": "blocked", "failed": "failed"}.get(res.status, "ok")
                return res
            except (LLMRateLimitError, LLMTimeoutError) as e:
                status = "failed"
                span.record_exception(e)
                return AgentResult(agent=self.name, status="failed", message="The assistant is busy right now. Please try again shortly, "
                                   "or contact the reception desk.", data={"error_code": e.code})
            except AppError as e:
                status = "failed"
                span.record_exception(e)
                log_event(log, "agent.failed", level=40, agent=self.name, error_code=e.code)
                return AgentResult(agent=self.name, status="failed", message=self.friendly_error(e), data={"error_code": e.code})
            except Exception as e:
                status = "failed"
                span.record_exception(e)
                log.exception("agent error", extra={"event": "agent.error", "agent": self.name})
                return AgentResult(agent=self.name, status="failed", message="Sorry, something went wrong. A staff member can help you.",
                                   data={"error_code": "INTERNAL_ERROR"})
            finally:
                ms = (time.perf_counter() - start) * 1000
                span.set_attribute("status", status)
                M.agent_runs.add(1, {"agent": self.name, "status": status})
                M.agent_duration_ms.record(ms, {"agent": self.name})
                log_event(audit_log, "agent.run", agent=self.name, status=status, duration_ms=round(ms, 1), user_role=req.caller.role,
                          patient_ref=patient_ref(req.context.get("patient_id") or req.caller.patient_id), audit=True,
                          intent=req.intent)

    async def on_input_blocked(self, req: AgentRequest, g: engine.GuardrailResult) -> AgentResult:
        status = "escalated" if g.escalate else "blocked"
        return AgentResult(agent=self.name, status=status, message=g.message or "", data={"rule": g.rule, "rules": g.rules},
                           ai_generated=False)

    def friendly_error(self, e: AppError) -> str:
        if e.code in ("AUTH_FORBIDDEN",):
            return "I can only access information you are allowed to see."
        if e.code in ("DB_CONFLICT",):
            return "That slot was just taken. Let me find you another one."
        if e.code in ("DEP_UNAVAILABLE", "DEP_TIMEOUT"):
            return "A hospital system is temporarily unavailable. Please try again in a few minutes."
        if e.code == "NOT_FOUND":
            return "I couldn't find that record."
        return "I couldn't complete that request."

    async def _run(self, req: AgentRequest) -> AgentResult:
        raise NotImplementedError

    def card(self, url: str) -> dict:
        """A2A agent card."""
        return {"name": self.name, "description": self.description, "url": url, "version": "1.0.0",
                "protocolVersion": "0.3.0", "preferredTransport": "JSONRPC",
                "capabilities": {"streaming": False, "pushNotifications": False},
                "defaultInputModes": ["application/json", "text/plain"], "defaultOutputModes": ["application/json"],
                "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}}, "security": [{"bearer": []}],
                "skills": self.skills}
