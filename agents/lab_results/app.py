"""A2A service for the lab_results agent:  uvicorn agents.lab_results.app:app --port 8000"""
import os

os.environ.setdefault("SERVICE_NAME", "agent-lab-results")

from ..core.a2a import create_agent_app  # noqa: E402
from .agent import LabResultsAgent  # noqa: E402

app = create_agent_app(LabResultsAgent())
