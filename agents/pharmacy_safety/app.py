"""A2A service for the pharmacy_safety agent:  uvicorn agents.pharmacy_safety.app:app --port 8000"""
import os

os.environ.setdefault("SERVICE_NAME", "agent-pharmacy-safety")

from ..core.a2a import create_agent_app  # noqa: E402
from .agent import PharmacySafetyAgent  # noqa: E402

app = create_agent_app(PharmacySafetyAgent())
