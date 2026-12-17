"""Lab Results Agent (AG-4).

- Critical value (event CriticalLabValueDetected): L3 - page the ordering doctor at once
  (idempotent per alert), then draft a patient explanation (L2).
- Result ready / doctor request: L1 summary of abnormal flags for the doctor + L2 patient
  explanation draft. The patient sees the explanation only after a doctor releases it.
Explanations state within/above/below the usual range in plain language; never a diagnosis.
"""
from __future__ import annotations

from ..core.base import BaseAgent
from ..core.types import AgentRequest, AgentResult, Approval
from ..rag.knowledge import retrieve

DIRECTION = {"normal": "within the usual range", "low": "below the usual range", "high": "above the usual range",
             "critical_low": "well below the usual range", "critical_high": "well above the usual range"}


class LabResultsAgent(BaseAgent):
    name = "lab_results"
    description = "Flags abnormal results, alerts the doctor to critical values within a minute, drafts patient-friendly explanations for doctor release."
    skills = [{"id": "critical_alert", "name": "Critical value alert", "description": "Pages the ordering doctor (L3)"},
              {"id": "explain", "name": "Explanation draft", "description": "Plain-language explanation for doctor approval (L2)"}]

    def explanation(self, order: dict) -> tuple[str, list[str]]:
        lines, sources = [], []
        for r in order["results"]:
            hit = retrieve(f"{r['name']} {r['test_code']}", k=1)
            meaning = ""
            if hit and r["name"].split()[0].lower() in hit[0]["section"].lower():
                sentences = [s for s in hit[0]["text"].split(". ") if "range" not in s.lower() and "critical" not in s.lower()]
                meaning = (" " + sentences[0].rstrip(".") + ".") if sentences else ""
                sources.append(hit[0]["citation"])
            lines.append(f"{r['name']}: {r['value']:g} {r['unit']}, which is {DIRECTION.get(r['flag'], 'recorded')} ({r['reference']}).{meaning}")
        text = ("Your test results:\n" + "\n".join(lines) +
                "\nYour doctor will explain what these results mean for you and whether anything needs to be done.")
        return text, sources

    async def _run(self, req: AgentRequest) -> AgentResult:
        res = AgentResult(agent=self.name)
        ctx = req.context
        order_id = ctx.get("order_id")
        if not order_id:
            res.status, res.message = "failed", "order_id is required"
            return res
        if req.intent == "critical":
            await self.tool(req, "notify_doctor", res, alert_id=ctx["alert_id"], doctor_id=ctx.get("doctor_id") or "on-call-doctor",
                            order_id=order_id, test=ctx.get("test", "?"))
            res.data["doctor_notified"] = True
        order = await self.tool(req, "get_result", res, order_id=order_id)
        abnormal = [r for r in order["results"] if r["flag"] != "normal"]
        res.data.update({"order_id": order_id, "abnormal": [{"test": r["test_code"], "flag": r["flag"], "source": r["source"]} for r in abnormal],
                         "critical": [r["test_code"] for r in abnormal if r["flag"].startswith("critical")]})
        res.sources = [r["source"] for r in order["results"]]
        if not abnormal and req.intent != "explain":
            res.message = f"All results for {order_id} are within the reference range."
            return res
        text, cites = self.explanation(order)
        res.sources += cites
        draft = await self.tool(req, "save_explanation_draft", res, order_id=order_id, text=text)
        res.status = "needs_approval"
        res.approval = Approval(action="release_lab_explanation", role="doctor",
                                payload={"explanation_id": draft["explanation_id"], "order_id": order_id},
                                summary=f"Patient explanation for {order_id} ({len(abnormal)} flagged result(s))")
        flagged = "; ".join(f"{r['name']} {r['flag'].replace('_', ' ')}" for r in abnormal) or "no flags"
        prefix = "CRITICAL value: the ordering doctor has been paged. " if req.intent == "critical" else ""
        res.message = f"{prefix}Order {order_id}: {flagged}. A patient explanation draft is waiting for doctor release."
        res.data["explanation_draft"] = text
        return res
