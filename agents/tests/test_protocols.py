"""MCP and A2A wiring: real MCP streamable-HTTP server and client; A2A JSON-RPC host and client."""
import asyncio
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from shcommon.auth import issue_token, service_token

from agents.concierge.agent import ConciergeAgent
from agents.core.a2a import A2AClient, create_agent_app
from agents.core.fakes import FakeBackend, FakeToolClient
from agents.core.tools import MCPToolClient
from agents.core.types import AgentRequest, Caller


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def mcp_url():
    from agents.mcp_servers import impl, servers

    backend = FakeBackend()

    def fake(name):
        async def f(caller, **kw):
            return await backend.call(name, kw, caller)
        return f

    original = dict(impl.TOOLS)
    for n in impl.TOOLS:
        impl.TOOLS[n] = fake(n)
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(servers.create_app(), host="127.0.0.1", port=port, log_level="error"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.1)
    yield f"http://127.0.0.1:{port}", backend
    server.should_exit = True
    impl.TOOLS.update(original)


def test_mcp_tool_call_with_caller_identity(mcp_url, monkeypatch):
    base, backend = mcp_url
    for srv in ("appointment", "emr"):
        monkeypatch.setenv(f"MCP_{srv.upper()}_URL", f"{base}/{srv}/mcp")
    client = MCPToolClient()
    caller = Caller(sub="u1", role="patient", patient_id="P-000001", token=issue_token("u1", "patient", patient_id="P-000001"))

    async def go():
        day = sorted(s["start"][:10] for s in backend.slots.values())[0]
        slots = await client.call("concierge", "search_slots", {"department": "dermatology", "date": day}, caller)
        assert slots and slots[0]["department"] == "dermatology"
        booked = await client.call("concierge", "book_appointment", {"slot_id": slots[0]["slot_id"], "patient_id": "P-000001", "confirmed": True}, caller)
        assert booked["status"] == "booked"
        allergies = await client.call("triage", "get_allergies", {"patient_id": "P-000001"}, caller)
        assert allergies[0]["substance"] == "Penicillin"
    asyncio.run(go())


def test_mcp_rejects_unconfirmed_booking_and_disallowed_tool(mcp_url, monkeypatch):
    base, backend = mcp_url
    monkeypatch.setenv("MCP_APPOINTMENT_URL", f"{base}/appointment/mcp")
    client = MCPToolClient()
    caller = Caller(sub="u1", role="patient", patient_id="P-000001", token=issue_token("u1", "patient", patient_id="P-000001"))
    from shcommon.errors import AppError

    async def go():
        with pytest.raises(AppError):
            await client.call("concierge", "book_appointment", {"slot_id": "x", "patient_id": "P-000001", "confirmed": False}, caller)
        with pytest.raises(AppError):  # allow-list: triage agent may not book
            await client.call("triage", "book_appointment", {"slot_id": "x", "patient_id": "P-000001", "confirmed": True}, caller)
    asyncio.run(go())


def test_a2a_card_and_message_send():
    backend = FakeBackend()
    app = create_agent_app(ConciergeAgent(tools=FakeToolClient(backend)))
    transport = httpx.ASGITransport(app=app)

    async def go():
        import os
        os.environ["A2A_CONCIERGE_URL"] = "http://agent-concierge/"
        client = A2AClient(transport=transport)
        card = await client.discover("concierge")
        assert card["name"] == "concierge" and card["skills"]
        tok = issue_token("u-p1", "patient", patient_id="P-000001")
        req = AgentRequest(message="what are the visiting hours in the ICU", caller=Caller(sub="u-p1", role="patient", patient_id="P-000001", token=tok))
        res = await client.send("concierge", req, service_token("orchestrator"))
        assert res.status == "ok" and res.sources
        del os.environ["A2A_CONCIERGE_URL"]
    asyncio.run(go())


def test_a2a_payload_cannot_upgrade_role():
    from fastapi.testclient import TestClient
    app = create_agent_app(ConciergeAgent(tools=FakeToolClient()))
    tok = issue_token("u-p1", "patient", patient_id="P-000001")
    body = {"message": "list my appointments", "caller": {"sub": "x", "role": "receptionist"}, "context": {"patient_id": "P-000002"}}
    r = TestClient(app).post("/v1/run", json=body, headers={"authorization": f"Bearer {tok}"}).json()
    # identity comes from the token (patient P-000001), so P-000002's data is not reachable
    assert r["status"] == "ok" and "no upcoming" in r["message"].lower()
