"""Operations Agent (AG-7), autonomy L1 (advisory only).

Daily operations brief and surge warnings. Data is gathered with a PARALLEL fan-out
(asyncio.gather) and every figure in the brief carries the source query it came from.
"""
from __future__ import annotations

import asyncio
from datetime import date

from ..core.base import BaseAgent
from ..core.types import AgentRequest, AgentResult

OCCUPANCY_SURGE = 0.85
WAIT_SURGE_MIN = 45
NOSHOW_HIGH = 0.15


class OperationsAgent(BaseAgent):
    name = "operations"
    description = "Daily operations brief (occupancy, waits, no-show risk, stock) and surge warnings; every figure traces to a query."
    skills = [{"id": "daily_brief", "name": "Daily brief", "description": "Occupancy, waiting times, no-shows, stock, critical alerts"},
              {"id": "surge", "name": "Surge warning", "description": "Warnings and recommendations when thresholds are crossed"}]

    async def _run(self, req: AgentRequest) -> AgentResult:
        res = AgentResult(agent=self.name)
        day = req.context.get("date", date.today().isoformat())
        occ, waits, stock, crit = await asyncio.gather(
            self.tool(req, "get_occupancy", res), self.tool(req, "get_waiting_times", res, day=day),
            self.tool(req, "get_stock_alerts", res), self.tool(req, "query_metrics", res, name="sh.lab.critical_alerts"))
        figures, warnings, recs = [], [], []

        def fig(label: str, value, source: str) -> None:
            figures.append({"label": label, "value": value, "source": source})

        fig("Bed occupancy (all wards)", f"{occ['occupied']}/{occ['total_beds']} ({occ['ratio']:.0%})", occ["source"])
        for ward, w in occ["wards"].items():
            fig(f"Occupancy {ward}", f"{w['ratio']:.0%}", occ["source"])
            if w["ratio"] >= OCCUPANCY_SURGE:
                warnings.append(f"{ward} occupancy {w['ratio']:.0%} (threshold {OCCUPANCY_SURGE:.0%})")
                recs.append(f"Review planned discharges in {ward} before noon and prepare overflow beds.")
        for dept, d in waits["departments"].items():
            if d.get("avg_wait_min") is not None:
                fig(f"Average OPD wait {dept}", f"{d['avg_wait_min']} min", waits["source"])
                if d["avg_wait_min"] >= WAIT_SURGE_MIN:
                    warnings.append(f"{dept} average wait {d['avg_wait_min']} min (threshold {WAIT_SURGE_MIN})")
                    recs.append(f"Consider an extra consultation session in {dept} or redirect walk-ins.")
            fig(f"No-show rate {dept}", f"{d['no_show_rate']:.0%}", waits["source"])
            if d["no_show_rate"] >= NOSHOW_HIGH:
                warnings.append(f"{dept} no-show rate {d['no_show_rate']:.0%}")
                recs.append(f"Send an extra reminder for tomorrow's {dept} appointments and offer freed slots to the waiting list.")
        for s in stock:
            fig(f"Stock {s['code']}", f"{s['stock']} units (reorder level {s['reorder_level']})", s["source"])
            recs.append(f"Raise a purchase order for {s['code']}.")
        if crit.get("value") is not None:
            fig("Critical lab alerts (24 h)", crit["value"], crit["source"])
        res.data = {"date": day, "figures": figures, "surge_warnings": warnings, "recommendations": recs, "advisory_only": True}
        res.sources = sorted({f["source"] for f in figures})
        head = "SURGE WARNING: " + "; ".join(warnings) + ". " if warnings else "No surge thresholds crossed. "
        res.message = head + f"Brief for {day}: " + "; ".join(f"{f['label']} {f['value']}" for f in figures[:8]) + \
            (". Recommendations: " + " ".join(recs) if recs else "") + " (Advisory only; managers decide.)"
        return res
