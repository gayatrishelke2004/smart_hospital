"""Pharmacy Safety Agent (AG-5), autonomy L1.

Checks a prescription for allergy conflicts, drug interactions, duplicate therapy, dose above
the maximum daily dose and stock. Rules come from the knowledge base (drug_interactions.md)
and every warning cites its source. The pharmacist approves or overrides with a reason.
"""
from __future__ import annotations

import math
import re
from functools import lru_cache
from itertools import combinations

from ..core.base import BaseAgent
from ..core.types import AgentRequest, AgentResult
from ..rag.knowledge import KNOWLEDGE_DIR

FREQ = {"OD": 1, "BD": 2, "TDS": 3, "QID": 4, "HS": 1, "SOS": 1, "STAT": 1}
ALLERGY_CLASSES = {"penicillin": "penicillin", "amoxicillin": "penicillin", "nsaid": "nsaid", "ibuprofen": "nsaid", "aspirin": "nsaid",
                   "macrolide": "macrolide", "azithromycin": "macrolide", "clarithromycin": "macrolide", "statin": "statin",
                   "sulfa": "sulfonamide"}
SRC = "drug_interactions.md"


@lru_cache
def interaction_table() -> list[dict]:
    rows = []
    text = (KNOWLEDGE_DIR / SRC).read_text(encoding="utf-8")
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 5 and cells[0] not in ("id",) and not set(cells[0]) <= set("-"):
            rows.append({"id": cells[0], "a": cells[1], "b": cells[2], "severity": cells[3], "effect": cells[4]})
    return rows


def allergy_class(substance: str) -> str | None:
    s = substance.lower()
    for k, v in ALLERGY_CLASSES.items():
        if k in s:
            return v
    return None


class PharmacySafetyAgent(BaseAgent):
    name = "pharmacy_safety"
    description = "Checks prescriptions for interactions, allergies, dose ranges and stock; warnings cite the knowledge-base source."
    skills = [{"id": "check_prescription", "name": "Prescription safety check", "description": "Warnings with sources for the pharmacist"}]

    async def _run(self, req: AgentRequest) -> AgentResult:
        res = AgentResult(agent=self.name)
        rx_id = req.context.get("prescription_id")
        if not rx_id:
            res.status, res.message = "failed", "prescription_id is required"
            return res
        rx = await self.tool(req, "get_prescription", res, prescription_id=rx_id)
        allergies = await self.tool(req, "get_allergies", res, patient_id=rx["patient_id"])
        drugs = {}
        for item in rx["items"]:
            drugs[item["drug_code"]] = await self.tool(req, "get_drug", res, drug_code=item["drug_code"])
        warnings: list[dict] = []
        # allergies
        for a in allergies:
            cls = allergy_class(a["substance"])
            for code, d in drugs.items():
                if cls and d["class"] == cls:
                    warnings.append({"type": "allergy", "severity": "high", "drug": code,
                                     "message": f"{d['name']} is in the {cls} class; patient has a recorded {a['substance']} allergy.",
                                     "source": f"{a['source']}; {SRC}#allergy-classes"})
        # interactions and duplicates (within the prescription)
        table = interaction_table()
        for (c1, d1), (c2, d2) in combinations(drugs.items(), 2):
            for row in table:
                if {d1["class"], d2["class"]} == {row["a"], row["b"]} or (row["a"] == row["b"] == d1["class"] == d2["class"]):
                    warnings.append({"type": "interaction", "severity": row["severity"], "drug": f"{c1}+{c2}", "message": row["effect"],
                                     "source": f"{SRC}#interactions ({row['id']})"})
                    break
        # dose
        for item in rx["items"]:
            d = drugs[item["drug_code"]]
            daily = item["dose_mg"] * FREQ.get(item["frequency"], 1)
            if daily > d["max_daily_mg"]:
                warnings.append({"type": "dose", "severity": "high", "drug": item["drug_code"],
                                 "message": f"Daily dose {daily:g} mg exceeds the reference maximum of {d['max_daily_mg']:g} mg.",
                                 "source": f"{SRC}#maximum-daily-doses-adult"})
            if item["days"] > 90:
                warnings.append({"type": "duration", "severity": "moderate", "drug": item["drug_code"],
                                 "message": f"Duration of {item['days']} days is unusually long; please verify.", "source": "pharmacy policy"})
            stock = await self.tool(req, "check_stock", res, drug_code=item["drug_code"])
            units = max(1, math.ceil(item["dose_mg"] / d["strength_mg"])) * FREQ.get(item["frequency"], 1) * item["days"]
            if stock["stock"] < units:
                warnings.append({"type": "stock", "severity": "moderate", "drug": item["drug_code"],
                                 "message": f"Insufficient stock: {units} units needed, {stock['stock']} available.", "source": "pharmacy-service stock"})
            elif stock["low"]:
                warnings.append({"type": "stock", "severity": "info", "drug": item["drug_code"],
                                 "message": "Stock at or below reorder level.", "source": "pharmacy-service stock"})
        await self.tool(req, "attach_warnings", res, prescription_id=rx_id, warnings=warnings)
        res.data = {"prescription_id": rx_id, "warnings": warnings, "decision_required_by": "pharmacist",
                    "highest_severity": max((w["severity"] for w in warnings), key=lambda s: ["info", "moderate", "high"].index(s), default=None)}
        res.sources = sorted({re.sub(r" \(.*\)$", "", w["source"]) for w in warnings})
        if warnings:
            listed = " | ".join(f"[{w['severity'].upper()}] {w['message']} (source: {w['source']})" for w in warnings)
            res.message = f"{len(warnings)} warning(s) for {rx_id}: {listed} The pharmacist must approve, adjust or override with a reason."
        else:
            res.message = f"No interaction, allergy, dose or stock issues found for {rx_id}. Pharmacist verification is still required."
        return res
