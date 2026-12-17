"""A2A service for the clinical_docs agent:  uvicorn agents.clinical_docs.app:app --port 8000"""
import os

os.environ.setdefault("SERVICE_NAME", "agent-clinical-docs")

from ..core.a2a import create_agent_app  # noqa: E402
from .agent import ClinicalDocumentationAgent  # noqa: E402

app = create_agent_app(ClinicalDocumentationAgent())
