"""Azure OpenAI access for agents (LangChain), with safety and cost controls.

- Managed identity (Entra ID token provider); no API keys.
- Low temperature, per-request token cap (MAX_TOKENS_PER_REQUEST), daily token budget
  per agent (DAILY_TOKEN_BUDGET) -> when exceeded, agents fall back to their rule path.
- Every call is an llm.call span with deployment and token counts (never prompt text),
  and increments sh.llm.tokens / sh.llm.errors.
- 429 and timeouts are retried with backoff; persistent failure raises LLMRateLimitError /
  LLMTimeoutError so the agent can fall back (e.g. rule-based booking flow).
- If AOAI_ENDPOINT is not set, `available` is False and agents use deterministic logic only.
"""
from __future__ import annotations

import asyncio
import os
import threading
from datetime import date
from typing import Any, TypeVar

from pydantic import BaseModel
from shcommon.errors import LLMRateLimitError, LLMTimeoutError
from shcommon.logging import get_logger, log_event
from shcommon.resilience import backoff_delay
from shcommon.telemetry import M, get_tracer

log = get_logger("llm")
T = TypeVar("T", bound=BaseModel)


class TokenBudget:
    def __init__(self, daily_limit: int):
        self.daily_limit = daily_limit
        self.used: dict[tuple[str, date], int] = {}
        self.lock = threading.Lock()

    def remaining(self, agent: str) -> int:
        with self.lock:
            return self.daily_limit - self.used.get((agent, date.today()), 0)

    def add(self, agent: str, tokens: int) -> None:
        with self.lock:
            k = (agent, date.today())
            self.used[k] = self.used.get(k, 0) + tokens


BUDGET = TokenBudget(int(os.environ.get("DAILY_TOKEN_BUDGET", "200000")))


class LLM:
    def __init__(self, agent: str):
        self.agent = agent
        self.deployment = os.environ.get("CHAT_DEPLOYMENT", "gpt-4.1-mini")
        self.max_tokens = int(os.environ.get("MAX_TOKENS_PER_REQUEST", "800"))
        self.available = bool(os.environ.get("AOAI_ENDPOINT")) and os.environ.get("AGENTS_OFFLINE") != "1"
        self._model = None

    def model(self):
        if self._model is None:
            from azure.identity import DefaultAzureCredential, get_bearer_token_provider
            from langchain_openai import AzureChatOpenAI

            tp = get_bearer_token_provider(DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default")
            self._model = AzureChatOpenAI(
                azure_endpoint=os.environ["AOAI_ENDPOINT"], azure_deployment=self.deployment,
                api_version=os.environ.get("AOAI_API_VERSION", "2024-10-21"), azure_ad_token_provider=tp,
                temperature=0.1, max_tokens=self.max_tokens, timeout=float(os.environ.get("LLM_TIMEOUT_S", "20")), max_retries=0,
            )
        return self._model

    def can_call(self) -> bool:
        if not self.available:
            return False
        if BUDGET.remaining(self.agent) <= 0:
            log_event(log, "llm.budget_exhausted", level=30, agent=self.agent)
            return False
        return True

    async def structured(self, system: str, user: str, schema: type[T], attempts: int = 3) -> T | None:
        """Structured output (typed model). Returns None when the model is not available."""
        if not self.can_call():
            return None
        msgs = [("system", system), ("human", user)]
        runnable = self.model().with_structured_output(schema, include_raw=True)
        return await self._invoke(runnable, msgs, attempts, structured=True)

    async def text(self, system: str, user: str, attempts: int = 3) -> str | None:
        if not self.can_call():
            return None
        res = await self._invoke(self.model(), [("system", system), ("human", user)], attempts, structured=False)
        return getattr(res, "content", None) if res is not None else None

    async def _invoke(self, runnable: Any, msgs: list, attempts: int, structured: bool) -> Any:
        last: Exception | None = None
        for attempt in range(attempts):
            with get_tracer().start_as_current_span("llm.call") as span:
                span.set_attribute("deployment", self.deployment)
                span.set_attribute("agent", self.agent)
                try:
                    out = await runnable.ainvoke(msgs)
                    raw = out["raw"] if structured else out
                    usage = (getattr(raw, "usage_metadata", None) or {})
                    tin, tout = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
                    span.set_attribute("tokens_in", tin)
                    span.set_attribute("tokens_out", tout)
                    M.llm_tokens.add(tin, {"deployment": self.deployment, "kind": "prompt", "agent": self.agent})
                    M.llm_tokens.add(tout, {"deployment": self.deployment, "kind": "completion", "agent": self.agent})
                    BUDGET.add(self.agent, tin + tout)
                    if structured:
                        if out.get("parsing_error"):
                            raise ValueError("structured output parsing failed")
                        return out["parsed"]
                    return out
                except Exception as e:  # map provider errors to the taxonomy
                    code = _error_code(e)
                    M.llm_errors.add(1, {"code": code})
                    span.record_exception(e)
                    span.set_attribute("error.code", code)
                    last = e
                    if code == "filter":
                        break
                    await asyncio.sleep(backoff_delay(attempt, base=0.5, cap=8))
        code = _error_code(last) if last else "unknown"
        if code == "429":
            raise LLMRateLimitError("Azure OpenAI rate limited")
        if code == "timeout":
            raise LLMTimeoutError("Azure OpenAI timed out")
        log_event(log, "llm.failed", level=40, agent=self.agent, error_code=f"LLM_{code.upper()}")
        return None


def _error_code(e: Exception | None) -> str:
    name = type(e).__name__.lower() if e else ""
    text = str(e).lower() if e else ""
    if "ratelimit" in name or "429" in text:
        return "429"
    if "timeout" in name or "timed out" in text:
        return "timeout"
    if "content_filter" in text or "contentfilter" in name:
        return "filter"
    return "other"
