#!/usr/bin/env python3
"""Generates infra/observability/grafana/dashboards/smart-hospital.json (Prometheus metrics from the services).

    python infra/observability/build_grafana_dashboard.py
"""
import json
from pathlib import Path

P = {"type": "prometheus", "uid": "prometheus"}
panels, y = [], 0


def row(title):
    global y
    panels.append({"type": "row", "title": title, "collapsed": False, "gridPos": {"h": 1, "w": 24, "x": 0, "y": y}, "id": len(panels) + 1})
    y += 1


def ts(title, exprs, w=8, unit="short", kind="timeseries"):
    global y
    x = sum(p["gridPos"]["w"] for p in panels if p["gridPos"]["y"] == y and p["type"] != "row")
    if x + w > 24:
        y += 8
        x = 0
    panels.append({"type": kind, "title": title, "datasource": P, "id": len(panels) + 1,
                   "gridPos": {"h": 8, "w": w, "x": x, "y": y},
                   "fieldConfig": {"defaults": {"unit": unit}, "overrides": []},
                   "options": {"legend": {"displayMode": "list", "placement": "bottom"}, "reduceOptions": {"calcs": ["lastNotNull"]}},
                   "targets": [{"refId": chr(65 + i), "expr": e, "legendFormat": lg, "datasource": P} for i, (e, lg) in enumerate(exprs)]})


def end_row():
    global y
    y += 8


row("Platform and API")
ts("Request rate by service (req/s)", [('sum by (service_name) (rate({__name__=~"http_server.*duration.*_count"}[2m]))', "{{service_name}}")])
ts("p95 latency by service", [('histogram_quantile(0.95, sum by (service_name, le) (rate({__name__=~"http_server.*duration.*_bucket"}[5m])))', "{{service_name}}")], unit="s")
ts("Auth failures by reason", [('sum by (reason) (increase(sh_auth_failures_total[5m]))', "{{reason}}")])
end_row()
row("Clinical operations")
ts("Appointments booked by channel (1 h)", [('sum by (channel) (increase(sh_appointments_booked_total[1h]))', "{{channel}}")])
ts("No-shows by department (1 h)", [('sum by (department) (increase(sh_appointments_noshow_total[1h]))', "{{department}}")])
ts("Critical lab alerts by status", [('sum by (status) (increase(sh_lab_critical_alerts_total[1h]))', "{{status}}")])
end_row()
ts("Bed occupancy by ward", [('max by (ward) (sh_beds_occupancy_ratio)', "{{ward}}")], unit="percentunit")
ts("Prescriptions / invoices (1 h)", [('sum(increase(sh_prescriptions_issued_total[1h]))', "prescriptions"),
                                      ('sum by (type) (increase(sh_invoices_generated_total[1h]))', "invoices {{type}}")])
ts("Stock below reorder level", [('sum by (category) (increase(sh_pharmacy_stock_low_total[1h]))', "{{category}}")])
end_row()
row("Messaging and workflow")
ts("Events published vs consumed (per min)", [('sum(rate(sh_events_published_total[2m])) * 60', "published"),
                                              ('sum(rate(sh_events_consumed_total[2m])) * 60', "consumed")])
ts("Dead-lettered events", [('sum by (event_type, service) (increase(sh_events_dead_lettered_total[15m]))', "{{event_type}} @ {{service}}")])
ts("Event latency p95 (publish -> consume)", [('histogram_quantile(0.95, sum by (event_type, le) (rate({__name__=~"sh_events_latency_ms.*_bucket"}[5m])))', "{{event_type}}")], unit="ms")
end_row()
row("Agents and LLM")
ts("Agent runs by status", [('sum by (agent, status) (increase(sh_agent_runs_total[15m]))', "{{agent}} {{status}}")])
ts("Agent duration p95", [('histogram_quantile(0.95, sum by (agent, le) (rate({__name__=~"sh_agent_duration_ms.*_bucket"}[5m])))', "{{agent}}")], unit="ms")
ts("Guardrail blocks by rule", [('sum by (rule) (increase(sh_agent_guardrail_blocks_total[15m]))', "{{rule}}")])
end_row()
ts("Human approvals by outcome", [('sum by (agent, outcome) (increase(sh_agent_approvals_total[1h]))', "{{agent}} {{outcome}}")])
ts("LLM tokens (1 h)", [('sum by (agent, kind) (increase(sh_llm_tokens_total[1h]))', "{{agent}} {{kind}}")])
ts("LLM errors", [('sum by (code) (increase(sh_llm_errors_total[15m]))', "{{code}}")])

dash = {"title": "Smart Hospital - Overview", "uid": "smart-hospital", "schemaVersion": 39, "time": {"from": "now-1h", "to": "now"},
        "refresh": "30s", "tags": ["smart-hospital"], "panels": panels,
        "links": [{"title": "Traces (Jaeger)", "url": "http://localhost:16686", "type": "link", "targetBlank": True},
                  {"title": "Logs (Kibana)", "url": "http://localhost:5601/app/discover", "type": "link", "targetBlank": True}]}
out = Path(__file__).parent / "grafana" / "dashboards" / "smart-hospital.json"
out.write_text(json.dumps(dash, indent=2))
print(f"{out} ({sum(1 for p in panels if p['type'] != 'row')} panels)")
