"""Actions carried out AFTER a human approval, always with the APPROVER's token, through the
service APIs (which validate every write). Also the nurse-station escalation."""
from __future__ import annotations

from typing import Any

from shcommon.auth import service_token
from shcommon.errors import ValidationError
from shcommon.resilience import AsyncServiceClient


class Actions:
    def __init__(self) -> None:
        self.emr = AsyncServiceClient("emr")
        self.lab = AsyncServiceClient("lab")
        self.billing = AsyncServiceClient("billing")
        self.notification = AsyncServiceClient("notification")

    async def execute(self, action: str, payload: dict, approve: bool, token: str, edits: dict | None = None) -> dict[str, Any]:
        edits = edits or {}
        if action == "approve_summary":
            body: dict[str, Any] = {"approve": approve}
            if edits.get("statements"):
                body["statements"] = edits["statements"]
            return await self.emr.post(f"/v1/summaries/{payload['summary_id']}/decision", json=body, token=token)
        if action == "release_lab_explanation":
            body = {"release": approve}
            if edits.get("text"):
                body["text"] = edits["text"]
            return await self.lab.post(f"/v1/lab/explanations/{payload['explanation_id']}/decision", json=body, token=token)
        if action == "submit_claim":
            if not approve:
                return {"claim_id": payload["claim_id"], "status": "not_submitted"}
            return await self.billing.post(f"/v1/claims/{payload['claim_id']}/submit", token=token)
        raise ValidationError(f"Unknown action {action}")

    async def notify_nurse_station(self, reference: str, rules: list[str]) -> dict:
        return await self.notification.post("/v1/notifications", token=service_token("orchestrator"), json={
            "recipient_type": "staff", "recipient_id": "nurse-station", "template": "generic", "priority": "urgent", "channel": "pager",
            "variables": {"message": f"Emergency red flags ({', '.join(rules)}) reported in assistant session {reference}. Attend now."},
            "idempotency_key": f"redflag:{reference}"})

    async def notify_patient(self, patient_id: str, key: str, message: str) -> dict:
        return await self.notification.post("/v1/notifications", token=service_token("orchestrator"), json={
            "recipient_type": "patient", "recipient_id": patient_id, "template": "generic", "variables": {"message": message},
            "idempotency_key": key})
