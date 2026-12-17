"""Clinical Documentation Agent (AG-3), autonomy L2.

Builds encounter / discharge summary drafts ONLY from retrieved records. Every statement
carries the source record id; statements whose source is not in the record are dropped
(grounding check). The draft is saved as a draft and a doctor must edit/approve it.
"""
from __future__ import annotations

import re

from ..core.base import BaseAgent
from ..core.types import AgentRequest, AgentResult, Approval


def collect_sources(record: dict) -> set[str]:
    out: set[str] = set()
    for key in ("allergies", "vitals", "notes", "diagnoses", "lab_orders", "prescriptions"):
        out |= {x["source"] for x in record.get(key, []) if "source" in x}
    return out


def numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text))


class ClinicalDocumentationAgent(BaseAgent):
    name = "clinical_docs"
    description = "Drafts encounter and discharge summaries from recorded data, with a source for every statement; doctor approves."
    skills = [{"id": "encounter_summary", "name": "Encounter summary draft", "description": "Grounded draft for doctor approval"},
              {"id": "discharge_summary", "name": "Discharge summary draft", "description": "Grounded draft for doctor approval"}]

    def build_statements(self, rec: dict, results: dict[str, dict], kind: str) -> list[dict]:
        st: list[dict] = []
        notes = {k: [n for n in rec["notes"] if n["kind"] == k] for k in ("complaint", "findings", "plan", "progress", "triage")}
        for n in notes["complaint"]:
            st.append({"section": "Presenting complaint", "text": n["text"], "source": n["source"]})
        for a in rec.get("allergies", []):
            st.append({"section": "Allergies", "text": f"Allergy recorded: {a['substance']} ({a['severity']}).", "source": a["source"]})
        if rec["vitals"]:
            first = rec["vitals"][0]
            st.append({"section": "Observations", "source": first["source"],
                       "text": f"Vital signs on {first['recorded_at'][:10]}: temperature {first['temp_c']} C, "
                               f"pulse {first['pulse']}/min, BP {first['bp']}, SpO2 {first['spo2']}%."})
            if kind == "discharge" and len(rec["vitals"]) > 1:
                last = rec["vitals"][-1]
                st.append({"section": "Observations", "source": last["source"],
                           "text": f"Latest vital signs ({last['recorded_at'][:10]}): temperature {last['temp_c']} C, "
                                   f"pulse {last['pulse']}/min, BP {last['bp']}, SpO2 {last['spo2']}%."})
        for n in notes["findings"]:
            st.append({"section": "Examination findings", "text": n["text"], "source": n["source"]})
        for d in rec["diagnoses"]:
            st.append({"section": "Recorded diagnoses", "source": d["source"],
                       "text": f"{d['description']} ({d['code']}), as recorded by the treating doctor."})
        for o in rec["lab_orders"]:
            r = results.get(o["order_id"])
            if r:
                flagged = [f"{x['name']} {x['value']} {x['unit']} ({x['flag'].replace('_', ' ')})" for x in r["results"] if x["flag"] != "normal"]
                txt = f"Tests {', '.join(o['tests'])}: " + ("; ".join(flagged) + "; others within range." if flagged else "all within reference range.")
            else:
                txt = f"Tests {', '.join(o['tests'])} ordered; status {o['status']}."
            st.append({"section": "Investigations", "text": txt, "source": o["source"]})
        for p in rec["prescriptions"]:
            items = ", ".join(f"{i['drug_code']} {i['dose_mg']:g} mg {i['frequency']} for {i['days']} days" for i in p["items"])
            st.append({"section": "Medicines", "text": f"Prescribed: {items} (status {p['status']}).", "source": p["source"]})
        for n in notes["plan"]:
            st.append({"section": "Plan", "text": n["text"], "source": n["source"]})
        if kind == "discharge":
            for n in notes["progress"][-1:]:
                st.append({"section": "Condition at discharge", "text": n["text"], "source": n["source"]})
        return st

    async def _run(self, req: AgentRequest) -> AgentResult:
        res = AgentResult(agent=self.name)
        enc_id = req.context.get("encounter_id")
        kind = req.context.get("kind", "encounter")
        if not enc_id:
            res.status, res.message = "failed", "encounter_id is required"
            return res
        rec = await self.tool(req, "get_encounter", res, encounter_id=enc_id)
        results = {}
        for o in rec["lab_orders"]:
            if o["status"] == "resulted":
                results[o["order_id"]] = await self.tool(req, "get_results", res, order_id=o["order_id"])
        statements = self.build_statements(rec, results, kind)
        # grounding check: keep only statements whose source exists in the record and whose numbers appear in it
        known = collect_sources(rec)
        record_numbers = numbers(str(rec) + str(results))
        grounded = [s for s in statements if s["source"] in known and numbers(s["text"]) <= record_numbers]
        dropped = len(statements) - len(grounded)
        if not grounded:
            res.status, res.message = "failed", "Not enough recorded data to draft a summary."
            return res
        saved = await self.tool(req, "save_summary_draft", res, encounter_id=enc_id, kind=kind,
                                statements=[{"text": f"{s['section']}: {s['text']}", "source": s["source"]} for s in grounded])
        res.status = "needs_approval"
        res.sources = sorted({s["source"] for s in grounded})
        res.data = {"summary_id": saved["summary_id"], "kind": kind, "statements": grounded, "dropped_ungrounded": dropped}
        res.approval = Approval(action="approve_summary", role="doctor", payload={"summary_id": saved["summary_id"], "encounter_id": enc_id},
                                summary=f"{kind.title()} summary draft for {enc_id} ({len(grounded)} statements)")
        res.message = (f"Draft {kind} summary ready for review ({len(grounded)} statements, each linked to its source record). "
                       "It is saved as a draft and needs your edit and approval before it becomes part of the record.")
        return res
