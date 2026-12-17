"""A2A host for an agent service and the A2A client used by the orchestrator.

Each agent runs as its own service (Phase 14 step 3) and exposes:
  GET  /.well-known/agent-card.json   agent card (also /.well-known/agent.json)
  POST /                              JSON-RPC 2.0 "message/send" (A2A); the message carries one
                                      data part with an AgentRequest; the reply is a completed Task
                                      whose artifact carries the AgentResult
  POST /v1/run                        plain JSON convenience endpoint (same contract)
  GET  /health
Calls require a bearer token (the end user's or the orchestrator's service identity).
"""
from __future__ import annotations

import os
import uuid
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from opentelemetry import propagate
from shcommon.auth import authenticate
from shcommon.context import get_correlation_id
from shcommon.errors import DependencyUnavailableError, install_error_handlers
from shcommon.logging import setup_logging
from shcommon.middleware import CorrelationIdMiddleware
from shcommon.telemetry import get_tracer, setup_telemetry

from .base import BaseAgent
from .types import AgentRequest, AgentResult, Caller


def _caller_for(request: Request, agent_req: AgentRequest) -> AgentRequest:
    """The identity in the token wins over anything in the payload (no privilege escalation)."""
    u = authenticate(request)
    token = request.headers["authorization"].split(" ", 1)[1]
    if u.role == "system" and agent_req.caller.role != "system":
        # orchestrator acting for a user: keep the user's identity but never upgrade it
        caller = Caller(**agent_req.caller.model_dump(), token=request.headers.get("x-user-token") or token)
    else:
        caller = Caller(sub=u.sub, role=u.role, patient_id=u.patient_id, staff_id=u.staff_id, token=token)
    return agent_req.model_copy(update={"caller": caller})


def create_agent_app(agent: BaseAgent) -> FastAPI:
    setup_logging(f"agent-{agent.name}", os.environ.get("LOG_LEVEL", "INFO"))
    app = FastAPI(title=f"{agent.name} agent", version="1.0")
    app.add_middleware(CorrelationIdMiddleware)
    install_error_handlers(app)
    setup_telemetry(f"agent-{agent.name}", app)
    public_url = os.environ.get("A2A_PUBLIC_URL", f"http://agent-{agent.name.replace('_', '-')}:8000/")

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "agent": agent.name}

    @app.get("/.well-known/agent-card.json")
    @app.get("/.well-known/agent.json")
    def card() -> dict:
        return agent.card(public_url)

    @app.post("/v1/run")
    async def run(body: AgentRequest, request: Request) -> dict:
        return (await agent.run(_caller_for(request, body))).model_dump()

    @app.post("/")
    async def jsonrpc(request: Request) -> JSONResponse:
        rpc = await request.json()
        rid = rpc.get("id")
        if rpc.get("method") != "message/send":
            return JSONResponse({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Method not found"}})
        parts = rpc.get("params", {}).get("message", {}).get("parts", [])
        data = next((p.get("data") for p in parts if p.get("kind") == "data"), None)
        if data is None:
            return JSONResponse({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "Expected a data part with an AgentRequest"}})
        req = _caller_for(request, AgentRequest.model_validate(data))
        res = await agent.run(req)
        task = {"kind": "task", "id": uuid.uuid4().hex, "contextId": req.conversation_id or uuid.uuid4().hex,
                "status": {"state": "completed" if res.status not in ("failed",) else "failed"},
                "artifacts": [{"artifactId": uuid.uuid4().hex, "name": "agent-result", "parts": [{"kind": "data", "data": res.model_dump()}]}]}
        return JSONResponse({"jsonrpc": "2.0", "id": rid, "result": task})

    return app


class A2AClient:
    """Orchestrator side. Discovers agents by card and sends message/send requests.

    A2A_<AGENT>_URL (e.g. A2A_LAB_RESULTS_URL) points at each agent service. When an agent
    has no URL and an in-process instance is registered (tests / single-process mode), it
    is called directly.
    """

    def __init__(self, local_agents: dict[str, BaseAgent] | None = None, transport: httpx.AsyncBaseTransport | None = None):
        self.local = local_agents or {}
        self._transport = transport
        self._clients: dict[int, httpx.AsyncClient] = {}
        self.cards: dict[str, dict] = {}

    @property
    def http(self) -> httpx.AsyncClient:
        """One client per event loop (event-triggered runs use their own loop)."""
        import asyncio

        key = id(asyncio.get_running_loop())
        if key not in self._clients:
            self._clients[key] = httpx.AsyncClient(timeout=float(os.environ.get("A2A_TIMEOUT_S", "60")), transport=self._transport)
        return self._clients[key]

    def url_for(self, agent: str) -> str | None:
        return os.environ.get(f"A2A_{agent.upper()}_URL")

    async def discover(self, agent: str) -> dict | None:
        url = self.url_for(agent)
        if not url:
            return None
        if agent not in self.cards:
            r = await self.http.get(url.rstrip("/") + "/.well-known/agent-card.json")
            self.cards[agent] = r.json()
        return self.cards[agent]

    async def send(self, agent: str, req: AgentRequest, service_token: str) -> AgentResult:
        if agent == "billing_insurance" and os.environ.get("FOUNDRY_AGENT_ID") and os.environ.get("FOUNDRY_PROJECT_ENDPOINT"):
            from ..billing_insurance.foundry import FoundryBillingClient  # agent hosted in Foundry Agent Service

            return await FoundryBillingClient().send(req)
        url = self.url_for(agent)
        if not url:
            if agent in self.local:
                return await self.local[agent].run(req)
            raise DependencyUnavailableError(f"No endpoint for agent {agent}")
        await self.discover(agent)
        headers = {"authorization": f"Bearer {service_token}", "x-correlation-id": get_correlation_id()}
        if req.caller.token:
            headers["x-user-token"] = req.caller.token
        propagate.inject(headers)
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": uuid.uuid4().hex, "method": "message/send",
                                "params": {"message": {"role": "user", "messageId": uuid.uuid4().hex, "kind": "message",
                                                       "parts": [{"kind": "data", "data": req.model_dump(mode="json")}]}}}
        with get_tracer().start_as_current_span("a2a.send") as span:
            span.set_attribute("agent", agent)
            try:
                r = await self.http.post(url, json=body, headers=headers)
            except httpx.TransportError as e:
                raise DependencyUnavailableError(f"agent {agent} unavailable") from e
            doc = r.json()
            if "error" in doc:
                raise DependencyUnavailableError(f"agent {agent}: {doc['error'].get('message')}")
            data = doc["result"]["artifacts"][0]["parts"][0]["data"]
            return AgentResult.model_validate(data)

