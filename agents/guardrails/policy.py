"""Per-agent tool allow-lists, write tools and autonomy levels (section 5.1).

Tool permissions are fixed by code and role, never by prompt.
"""
from __future__ import annotations

AUTONOMY = {
    "orchestrator": "routes-only",
    "concierge": "L3",          # booking after explicit patient confirmation
    "triage": "L1",
    "clinical_docs": "L2",
    "lab_results": "L3/L2",     # critical alert L3; patient explanation L2
    "pharmacy_safety": "L1",
    "billing_insurance": "L2",
    "operations": "L1",
}

ALLOWED_TOOLS: dict[str, set[str]] = {
    "concierge": {"search_slots", "book_appointment", "reschedule", "cancel", "list_appointments", "get_patient_contact"},
    "triage": {"get_vitals", "get_allergies", "create_triage_note"},
    "clinical_docs": {"get_encounter", "get_orders", "get_results", "save_summary_draft"},
    "lab_results": {"get_result", "get_reference_range", "notify_doctor", "save_explanation_draft"},
    "pharmacy_safety": {"get_prescription", "get_allergies", "check_stock", "get_drug", "attach_warnings"},
    "billing_insurance": {"get_invoice", "get_charges", "precheck_claim"},
    "operations": {"query_metrics", "get_occupancy", "get_waiting_times", "get_stock_alerts"},
}

# write tools: need explicit confirmation (L3) or are draft-only (L2) or are rule-validated
WRITE_TOOLS = {"book_appointment", "reschedule", "cancel", "create_triage_note", "save_summary_draft", "notify_doctor",
               "save_explanation_draft", "attach_warnings", "precheck_claim"}
CONFIRMATION_REQUIRED = {"book_appointment", "reschedule", "cancel"}

# which human role approves which L2 action
APPROVER_ROLE = {
    "approve_summary": "doctor",
    "release_lab_explanation": "doctor",
    "submit_claim": "billing_officer",
}

# roles allowed to talk to each agent through the orchestrator
AGENT_CALLERS = {
    "concierge": {"patient", "receptionist"},
    "triage": {"nurse", "doctor"},
    "clinical_docs": {"doctor"},
    "lab_results": {"doctor", "system"},
    "pharmacy_safety": {"pharmacist", "system"},
    "billing_insurance": {"billing_officer", "patient"},
    "operations": {"administrator"},
}

AI_DISCLAIMER = "AI-generated suggestion for decision support. A qualified staff member must review it. Not a diagnosis."
