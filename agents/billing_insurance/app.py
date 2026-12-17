"""A2A service for the billing_insurance agent:  uvicorn agents.billing_insurance.app:app --port 8000"""
import os

os.environ.setdefault("SERVICE_NAME", "agent-billing-insurance")

from ..core.a2a import create_agent_app  # noqa: E402
from .agent import BillingInsuranceAgent  # noqa: E402

app = create_agent_app(BillingInsuranceAgent())
