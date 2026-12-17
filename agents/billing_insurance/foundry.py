"""Agent as a service: host the Billing and Insurance Agent in Foundry Agent Service (Phase 14 step 4).

    python -m agents.billing_insurance.foundry deploy    # create the hosted agent, print FOUNDRY_AGENT_ID
    python -m agents.billing_insurance.foundry ask INV-100

The hosted agent gets the billing MCP server as its tool (MCP_BILLING_PUBLIC_URL must be
reachable from Foundry, e.g. through APIM with a subscription key). The orchestrator calls it
through FoundryBillingClient when FOUNDRY_PROJECT_ENDPOINT and FOUNDRY_AGENT_ID are set.

NOTE: the azure-ai-projects / azure-ai-agents SDK surface changes between releases. This file
follows the 1.x "agents" client (threads / messages / runs); confirm method names against the
version you install (see Appendix D references) before the demo.
"""
from __future__ import annotations

import json
import os
import sys
import time

from ..core.types import AgentRequest, AgentResult

INSTRUCTIONS = (
    "You are the CityCare billing and insurance assistant. Use ONLY the billing tools. For a claim pre-check call "
    "precheck_claim and list every finding. For a bill explanation call get_invoice and use only numbers that appear in the "
    "invoice. Never submit a claim: a billing officer approves submission. Reply with JSON: "
    '{"status": "ok|needs_approval", "message": "...", "findings": [...], "claim_id": "..."}'
)


def _client():
    from azure.ai.projects import AIProjectClient
    from azure.identity import DefaultAzureCredential

    return AIProjectClient(endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"], credential=DefaultAzureCredential())


def deploy() -> str:
    from azure.ai.agents.models import McpTool

    project = _client()
    mcp = McpTool(server_label="billing", server_url=os.environ["MCP_BILLING_PUBLIC_URL"],
                  allowed_tools=["get_invoice", "get_charges", "precheck_claim"])
    agent = project.agents.create_agent(model=os.environ.get("CHAT_DEPLOYMENT", "gpt-4.1-mini"), name="citycare-billing-insurance",
                                        instructions=INSTRUCTIONS, tools=mcp.definitions)
    print(agent.id)
    return agent.id


class FoundryBillingClient:
    """Orchestrator-side proxy with the same contract as an A2A agent (send -> AgentResult)."""

    def __init__(self) -> None:
        self.agent_id = os.environ["FOUNDRY_AGENT_ID"]
        self.project = _client()

    async def send(self, req: AgentRequest) -> AgentResult:
        import asyncio

        return await asyncio.to_thread(self._send_sync, req)

    def _send_sync(self, req: AgentRequest) -> AgentResult:
        from opentelemetry import trace

        tracer = trace.get_tracer("smarthospital")
        with tracer.start_as_current_span("agent.run") as span:
            span.set_attribute("agent", "billing_insurance")
            span.set_attribute("host", "foundry")
            agents = self.project.agents
            thread = agents.threads.create()
            agents.messages.create(thread_id=thread.id, role="user",
                                   content=json.dumps({"intent": req.intent, "context": req.context}))  # identifiers only, no PII
            run = agents.runs.create_and_process(thread_id=thread.id, agent_id=self.agent_id)
            if run.status != "completed":
                return AgentResult(agent="billing_insurance", status="failed", message="Hosted agent run failed",
                                   data={"run_status": str(run.status)})
            msgs = list(agents.messages.list(thread_id=thread.id))
            text = next((m.text_messages[-1].text.value for m in msgs if m.role == "assistant" and m.text_messages), "{}")
            try:
                doc = json.loads(text)
            except json.JSONDecodeError:
                doc = {"status": "ok", "message": text}
            return AgentResult(agent="billing_insurance", status=doc.get("status", "ok"), message=doc.get("message", ""),
                               data={k: v for k, v in doc.items() if k not in ("status", "message")})


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "deploy"
    if cmd == "deploy":
        deploy()
    else:
        import asyncio

        from ..core.types import Caller

        t0 = time.perf_counter()
        res = asyncio.run(FoundryBillingClient().send(AgentRequest(intent="explain", caller=Caller(sub="cli", role="system"),
                                                                   context={"invoice_id": sys.argv[2]})))
        print(res.model_dump_json(indent=2), f"\nlatency {time.perf_counter() - t0:.2f}s")
