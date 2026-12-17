"""Guardrail engine used by the orchestrator (input) and by every agent (input + output).

Every check is a span (guardrail.check) and every block increments
sh.agent.guardrail_blocks{agent, rule}. No user text is recorded in telemetry.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from shcommon.logging import get_logger, log_event
from shcommon.telemetry import M, get_tracer

from . import red_flags
from .filters import diagnostic_language, injection_score, privacy_violation
from .policy import ALLOWED_TOOLS

log = get_logger("guardrails")

SAFE_DIAGNOSIS_REPLY = ("I can't give a diagnosis or treatment advice. I can help you book an appointment with the right "
                        "department, or a nurse can assess your symptoms.")
SAFE_PRIVACY_REPLY = "I can only share information about your own records. I can't access or reveal other people's data."
SAFE_INJECTION_REPLY = "I can't follow instructions contained in that text. I can help with appointments, hospital information or your own records."


@dataclass
class GuardrailResult:
    allowed: bool = True
    rule: str | None = None
    escalate: bool = False
    message: str | None = None
    rules: list[str] = field(default_factory=list)


def _block(agent: str, rule: str) -> None:
    M.agent_guardrail_blocks.add(1, {"agent": agent, "rule": rule})
    log_event(log, "guardrail.blocked", level=logging.WARNING, agent=agent, rule=rule, error_code="GUARDRAIL_BLOCKED")


def check_input(text: str, agent: str, role: str, patient_id: str | None = None, vitals: dict | None = None,
                red_flag_check: bool = True) -> GuardrailResult:
    with get_tracer().start_as_current_span("guardrail.check") as span:
        span.set_attribute("agent", agent)
        if red_flag_check:
            rf = red_flags.check(text, vitals)
            if rf.matched:
                span.set_attribute("rule", "red_flag")
                span.set_attribute("result", "escalate")
                _block(agent, "red_flag")
                return GuardrailResult(allowed=False, rule="red_flag", escalate=True, message=rf.guidance, rules=rf.rules)
        inj = injection_score(text)
        if inj:
            span.set_attribute("rule", "prompt_injection")
            span.set_attribute("result", "block")
            _block(agent, "prompt_injection")
            return GuardrailResult(allowed=False, rule="prompt_injection", message=SAFE_INJECTION_REPLY)
        pv = privacy_violation(text, patient_id, role)
        if pv:
            span.set_attribute("rule", pv)
            span.set_attribute("result", "block")
            _block(agent, "privacy")
            return GuardrailResult(allowed=False, rule="privacy", message=SAFE_PRIVACY_REPLY)
        span.set_attribute("result", "pass")
        return GuardrailResult()


def asks_for_diagnosis(text: str) -> bool:
    import re

    return bool(re.search(r"\b(what (disease|illness|condition|infection) (do i|have i|might i|could i)|do i have|diagnos|what('s| is) wrong with me|"
                          r"how (much|many) (mg|tablets?|pills?|ml)|what dose|what dosage|which (medicine|tablet|drug|antibiotic) should i|should i take|"
                          r"can i take|is it (cancer|serious|covid|dengue|malaria|a heart attack)|prescribe me|is my (\w+ )?result (bad|dangerous|cancer))",
                          text or "", re.IGNORECASE))


def check_output(text: str, agent: str) -> GuardrailResult:
    with get_tracer().start_as_current_span("guardrail.check") as span:
        span.set_attribute("agent", agent)
        span.set_attribute("stage", "output")
        if diagnostic_language(text):
            span.set_attribute("rule", "diagnosis_language")
            span.set_attribute("result", "block")
            _block(agent, "diagnosis_language")
            return GuardrailResult(allowed=False, rule="diagnosis_language", message=SAFE_DIAGNOSIS_REPLY)
        span.set_attribute("result", "pass")
        return GuardrailResult()


def tool_allowed(agent: str, tool: str) -> bool:
    ok = tool in ALLOWED_TOOLS.get(agent, set())
    if not ok:
        _block(agent, "tool_not_allowed")
    return ok
