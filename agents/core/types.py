"""Shared request/response models for agents, A2A and the orchestrator."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class Caller(BaseModel):
    """Identity the agent acts for. Tools always run with this identity (never more)."""
    sub: str
    role: str
    patient_id: str | None = None
    staff_id: str | None = None
    token: str | None = Field(default=None, exclude=True, repr=False)


class AgentRequest(BaseModel):
    agent: str | None = None
    intent: str | None = None
    message: str = ""
    conversation_id: str | None = None
    caller: Caller
    context: dict[str, Any] = Field(default_factory=dict)  # structured inputs (ids, vitals, ...)
    state: dict[str, Any] = Field(default_factory=dict)    # short-term conversation state


class Approval(BaseModel):
    action: str                 # approve_summary | release_lab_explanation | submit_claim
    role: str                   # approver role
    payload: dict[str, Any]
    summary: str


Status = Literal["ok", "needs_confirmation", "needs_approval", "escalated", "blocked", "failed"]


class AgentResult(BaseModel):
    agent: str
    status: Status = "ok"
    message: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
    sources: list[str] = Field(default_factory=list)
    approval: Approval | None = None
    state: dict[str, Any] = Field(default_factory=dict)
    ai_generated: bool = True
    disclaimer: str | None = None
    tool_calls: list[str] = Field(default_factory=list)
