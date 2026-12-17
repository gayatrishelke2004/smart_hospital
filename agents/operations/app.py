"""A2A service for the operations agent:  uvicorn agents.operations.app:app --port 8000"""
import os

os.environ.setdefault("SERVICE_NAME", "agent-operations")

from ..core.a2a import create_agent_app  # noqa: E402
from .agent import OperationsAgent  # noqa: E402

app = create_agent_app(OperationsAgent())
