"""Billing and Insurance Agent (AG-6), autonomy L2.

- precheck: runs the billing service's deterministic claim rules and lists missing items;
  if ready, prepares the submission for a billing officer's approval (the agent never submits).
- explain: plain-language bill explanation built ONLY from invoice data; every number in the
  text must exist in the invoice (checked).
- anomalies: lines whose unit price differs from the tariff reference, duplicates.
This agent can also be hosted in Foundry Agent Service (see foundry.py).
"""
from __future__ import annotations

import re

from ..core.base import BaseAgent
from ..core.types import AgentRequest, AgentResult, Approval

# tariff reference (knowledge base: tariff_rules.md)
TARIFF = {"REG": 200.0, "CONS": 800.0, "CONS_IPD": 1000.0, "BED_GENERAL": 2000.0, "BED_ICU": 9000.0, "LAB_HB": 150.0, "LAB_WBC": 150.0,
          "LAB_PLT": 150.0, "LAB_GLU_F": 120.0, "LAB_NA": 180.0, "LAB_K": 180.0, "LAB_CREAT": 200.0, "LAB_TROP": 1200.0, "LAB_CRP": 450.0}
KIND_WORDS = {"bed": "Bed charges", "consultation": "Doctor consultations", "lab": "Laboratory tests", "pharmacy": "Medicines",
              "registration": "Registration", "procedure": "Procedures"}
DOC_LABELS = {"id_proof": "photo ID", "policy_card": "insurance policy card", "discharge_summary": "discharge summary",
              "admission_note": "admission note", "lab_reports": "lab reports", "prescription_copy": "prescription copy"}


def fmt(x: float) -> str:
    return f"{x:,.2f}"


def numbers_in(text: str) -> set[float]:
    return {float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*\.?\d*", text)}


class BillingInsuranceAgent(BaseAgent):
    name = "billing_insurance"
    description = "Pre-checks insurance claims, explains bills in plain language and flags billing anomalies; a billing officer approves submissions."
    skills = [{"id": "precheck", "name": "Claim pre-check", "description": "Missing documents and coding issues before submission"},
              {"id": "explain", "name": "Bill explanation", "description": "Plain-language explanation that matches the invoice exactly"}]

    async def _run(self, req: AgentRequest) -> AgentResult:
        intent = req.intent or ("precheck" if "claim" in req.message.lower() else "explain")
        if intent == "precheck":
            return await self.precheck(req)
        if intent == "anomalies":
            return await self.anomalies(req)
        return await self.explain(req)

    async def precheck(self, req: AgentRequest) -> AgentResult:
        res = AgentResult(agent=self.name)
        c = req.context
        out = await self.tool(req, "precheck_claim", res, invoice_id=c["invoice_id"], documents=c.get("documents", []),
                              diagnosis_codes=c.get("diagnosis_codes", []))
        res.data = out
        res.sources = ["billing-service claim rules", "insurance_policy.md#documents-required-for-a-claim"]
        blocking = [f for f in out["findings"] if f["severity"] == "blocking"]
        if blocking:
            items = [DOC_LABELS.get(f["item"], f["item"]) if f["type"] == "missing_document" else f.get("message", f["item"]) for f in blocking]
            res.message = f"Claim for {c['invoice_id']} is not ready. Missing or incorrect: " + "; ".join(items) + "."
            return res
        res.status = "needs_approval"
        res.approval = Approval(action="submit_claim", role="billing_officer", payload={"claim_id": out["claim_id"], "invoice_id": c["invoice_id"]},
                                summary=f"Submit claim {out['claim_id']} for invoice {c['invoice_id']}")
        warn = [f.get("message", f["item"]) for f in out["findings"]]
        res.message = f"Claim {out['claim_id']} passed the pre-check" + (f" with warnings: {'; '.join(warn)}" if warn else "") + \
            ". Waiting for billing officer approval to submit."
        return res

    async def explain(self, req: AgentRequest) -> AgentResult:
        res = AgentResult(agent=self.name)
        inv = await self.tool(req, "get_invoice", res, invoice_id=req.context["invoice_id"])
        groups: dict[str, float] = {}
        for ln in inv["lines"]:
            groups[ln["kind"]] = round(groups.get(ln["kind"], 0) + ln["amount"], 2)
        parts = [f"{KIND_WORDS.get(k, k.title())}: {fmt(v)}" for k, v in groups.items()]
        text = (f"Invoice {inv['invoice_id']} ({inv['type'].upper()}) totals {fmt(inv['total'])}. It is made up of " + "; ".join(parts) +
                f". Subtotal {fmt(inv['subtotal'])} plus tax {fmt(inv['tax'])} (tax applies to medicines only). "
                f"Paid so far {fmt(inv['paid'])}; balance due {fmt(inv['balance'])}.")
        allowed = {float(x) for ln in inv["lines"] for x in (ln["amount"], ln["quantity"], ln["unit_amount"], ln["tax"])}
        allowed |= {inv["total"], inv["subtotal"], inv["tax"], inv["paid"], inv["balance"], *groups.values()}
        allowed |= {float(n) for n in re.findall(r"\d+", inv["invoice_id"])}
        if not numbers_in(text) <= allowed:  # grounding: every figure must come from the invoice
            res.status, res.message = "failed", "Could not produce an explanation that matches the invoice exactly."
            return res
        res.message, res.sources = text, [ln["source"] for ln in inv["lines"]]
        res.data = {"invoice_id": inv["invoice_id"], "groups": groups}
        return res

    async def anomalies(self, req: AgentRequest) -> AgentResult:
        res = AgentResult(agent=self.name)
        inv = await self.tool(req, "get_invoice", res, invoice_id=req.context["invoice_id"])
        found, seen = [], set()
        for ln in inv["lines"]:
            ref = TARIFF.get(ln["code"])
            if ref is not None and abs(ref - ln["unit_amount"]) > 0.005:
                found.append({"line": ln["source"], "code": ln["code"], "issue": f"unit price {fmt(ln['unit_amount'])} differs from tariff {fmt(ref)}",
                              "source": "tariff_rules.md"})
            key = (ln["code"], ln["unit_amount"], ln["quantity"])
            if key in seen:
                found.append({"line": ln["source"], "code": ln["code"], "issue": "possible duplicate line", "source": "invoice"})
            seen.add(key)
        res.data = {"invoice_id": inv["invoice_id"], "anomalies": found}
        res.message = (f"{len(found)} possible anomaly(ies) on {inv['invoice_id']}: " + "; ".join(f"{a['code']} - {a['issue']}" for a in found)) if found \
            else f"No anomalies found on {inv['invoice_id']}."
        return res
