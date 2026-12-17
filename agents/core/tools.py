"""Tool clients used by agents.

  MCPToolClient       - production: calls the MCP servers over streamable HTTP with the
                        caller's token, correlation id and traceparent.
  InProcessToolClient - same tool code called in-process (no MCP hop); local development.
  FakeToolClient      - synthetic in-memory backend for tests, evaluation and offline demos.

Every call: per-agent allow-list check (code, not prompt), tool.call span, audit log line.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any

from opentelemetry import propagate
from shcommon.context import get_correlation_id
from shcommon.errors import AppError, AuthForbiddenError, DependencyUnavailableError
from shcommon.logging import get_logger, log_event
from shcommon.privacy import patient_ref
from shcommon.telemetry import get_tracer

from ..guardrails.engine import tool_allowed
from ..guardrails.policy import WRITE_TOOLS
from .types import Caller

log = get_logger("tools")
audit_log = get_logger("smarthospital.audit")


class ToolClient:
    async def _invoke(self, name: str, args: dict[str, Any], caller: Caller) -> Any:
        raise NotImplementedError

    async def call(self, agent: str, name: str, args: dict[str, Any], caller: Caller) -> Any:
        if not tool_allowed(agent, name):
            raise AuthForbiddenError(f"Tool {name} is not allowed for agent {agent}")
        start = time.perf_counter()
        with get_tracer().start_as_current_span("tool.call") as span:
            span.set_attribute("tool", name)
            span.set_attribute("agent", agent)
            status = "ok"
            try:
                return await self._invoke(name, args, caller)
            except AppError as e:
                status = e.code
                raise
            except Exception:
                status = "error"
                raise
            finally:
                ms = round((time.perf_counter() - start) * 1000, 1)
                span.set_attribute("status", status)
                span.set_attribute("duration_ms", ms)
                pid = args.get("patient_id") or caller.patient_id
                log_event(audit_log if name in WRITE_TOOLS else log, "agent.tool_call", tool=name, agent=agent, status=status,
                          duration_ms=ms, user_role=caller.role, patient_ref=patient_ref(pid), audit=name in WRITE_TOOLS)


class InProcessToolClient(ToolClient):
    async def _invoke(self, name: str, args: dict[str, Any], caller: Caller) -> Any:
        from ..mcp_servers.impl import TOOLS

        return await TOOLS[name](caller, **args)


class MCPToolClient(ToolClient):
    """MCP over streamable HTTP. MCP_<SERVER>_URL, e.g. MCP_APPOINTMENT_URL=http://mcp-servers:8000/appointment/mcp"""

    def url_for(self, server: str) -> str:
        return os.environ.get(f"MCP_{server.upper()}_URL", f"http://mcp-servers:8000/{server}/mcp")

    async def _invoke(self, name: str, args: dict[str, Any], caller: Caller) -> Any:
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        from ..mcp_servers.impl import TOOL_SERVER

        headers = {"authorization": f"Bearer {caller.token}", "x-correlation-id": get_correlation_id()}
        propagate.inject(headers)
        try:
            async with streamablehttp_client(self.url_for(TOOL_SERVER[name]), headers=headers, timeout=15) as (r, w, _):
                async with ClientSession(r, w) as session:
                    await session.initialize()
                    res = await session.call_tool(name, args)
        except (OSError, TimeoutError) as e:
            raise DependencyUnavailableError(f"MCP server for {name} unavailable") from e
        if res.isError:
            text = " ".join(getattr(c, "text", "") for c in res.content)
            if "confirmation required" in text.lower():
                from shcommon.errors import ValidationError
                raise ValidationError(text)
            raise DependencyUnavailableError(f"tool {name} failed: {text[:120]}")
        if res.structuredContent is not None:
            sc = res.structuredContent
            return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
        texts = [getattr(c, "text", "") for c in res.content]
        try:
            return json.loads(texts[0]) if len(texts) == 1 else [json.loads(t) for t in texts]
        except (json.JSONDecodeError, IndexError):
            return texts


def default_tool_client() -> ToolClient:
    mode = os.environ.get("AGENT_TOOLS", "mcp")
    if mode == "inprocess":
        return InProcessToolClient()
    if mode == "fake":
        from .fakes import FakeToolClient
        return FakeToolClient()
    return MCPToolClient()
