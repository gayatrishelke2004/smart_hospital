"""A2A service for the concierge agent:  uvicorn agents.concierge.app:app --port 8000"""
import os

os.environ.setdefault("SERVICE_NAME", "agent-concierge")

from ..core.a2a import create_agent_app  # noqa: E402
from .agent import ConciergeAgent  # noqa: E402

app = create_agent_app(ConciergeAgent())
