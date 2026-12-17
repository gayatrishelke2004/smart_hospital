"""A2A service for the triage agent:  uvicorn agents.triage.app:app --port 8000"""
import os

os.environ.setdefault("SERVICE_NAME", "agent-triage")

from ..core.a2a import create_agent_app  # noqa: E402
from .agent import TriageAgent  # noqa: E402

app = create_agent_app(TriageAgent())
