"""Agent registry: name -> class."""
from __future__ import annotations

from ..billing_insurance.agent import BillingInsuranceAgent
from ..clinical_docs.agent import ClinicalDocumentationAgent
from ..concierge.agent import ConciergeAgent
from ..lab_results.agent import LabResultsAgent
from ..operations.agent import OperationsAgent
from ..pharmacy_safety.agent import PharmacySafetyAgent
from ..triage.agent import TriageAgent

AGENTS = {a.name: a for a in (ConciergeAgent, TriageAgent, ClinicalDocumentationAgent, LabResultsAgent, PharmacySafetyAgent,
                              BillingInsuranceAgent, OperationsAgent)}


def build_all(tools=None) -> dict:
    return {name: cls(tools=tools) for name, cls in AGENTS.items()}
