#!/usr/bin/env python3
"""Generate the six Azure Workbook templates of section 7.6 into infra/monitoring/workbooks/.

    python infra/monitoring/build_workbooks.py

Every workbook has a TimeRange and a Service parameter and is built from saved queries.
Deploy with infra/monitoring/deploy-monitoring.sh (workbooks.bicep).
"""
from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).parent / "workbooks"
T = "| where TimeGenerated {TimeRange}"
SVC = "| where AppRoleName in ({Service})"


def panel(name: str, title: str, query: str, viz: str = "table", width: str = "50") -> dict:
    return {"type": 3, "name": name, "customWidth": width, "content": {
        "version": "KqlItem/1.0", "query": query.strip(), "size": 0, "title": title, "timeContextFromParameter": "TimeRange",
        "queryType": 0, "resourceType": "microsoft.operationalinsights/workspaces", "visualization": viz}}


def text(md: str) -> dict:
    return {"type": 1, "name": "text-" + str(abs(hash(md)) % 10000), "content": {"json": md}}


PARAMS = {"type": 9, "name": "parameters", "content": {"version": "KqlParameterItem/1.0", "parameters": [
    {"id": "time", "version": "KqlParameterItem/1.0", "name": "TimeRange", "type": 4, "isRequired": True, "value": {"durationMs": 86400000},
     "typeSettings": {"selectableValues": [{"durationMs": 3600000}, {"durationMs": 14400000}, {"durationMs": 86400000},
                                           {"durationMs": 604800000}, {"durationMs": 2592000000}]}},
    {"id": "svc", "version": "KqlParameterItem/1.0", "name": "Service", "type": 2, "multiSelect": True, "quote": "'", "delimiter": ",",
     "query": "AppRequests | where TimeGenerated > ago(7d) | distinct AppRoleName | order by AppRoleName asc", "value": ["value::all"],
     "defaultValue": "value::all", "typeSettings": {"showDefault": False, "additionalResourceOptions": ["value::all"]},
     "queryType": 0, "resourceType": "microsoft.operationalinsights/workspaces"}]}}

DASHBOARDS: dict[str, tuple[str, list[dict]]] = {
    "1-platform-service-health": ("Platform and Service Health (SRE, on-call)", [
        panel("slo", "SLO: gateway availability and booking latency/success", f"""
AppAvailabilityResults {T}
| summarize availability = round(100.0 * countif(Success == true) / count(), 2)
| extend target = 99.5
| extend booking_fast = toscalar(AppRequests {T} | where Name has 'POST /v1/appointments' | summarize round(100.0 * countif(DurationMs < 800) / count(), 2))
| extend booking_ok = toscalar(AppRequests {T} | where Name has 'POST /v1/appointments' | summarize round(100.0 * countif(toint(ResultCode) < 500) / count(), 2))""", "tiles", "100"),
        panel("rate", "Request rate per service", f"AppRequests {T} {SVC} | summarize requests = count() by bin(TimeGenerated, 5m), AppRoleName", "timechart"),
        panel("fail", "Failure rate per service", f"AppRequests {T} {SVC} | summarize failure_rate = 100.0 * countif(Success == false) / count() by bin(TimeGenerated, 5m), AppRoleName", "timechart"),
        panel("p95", "p95 latency per service (ms)", f"AppRequests {T} {SVC} | summarize p95 = percentile(DurationMs, 95) by bin(TimeGenerated, 5m), AppRoleName", "timechart"),
        panel("restarts", "Replicas and restarts per app", f"ContainerAppSystemLogs_CL {T} | where Reason_s in ('BackOff','ContainerTerminated','ImagePullBackOff','ErrImagePull','ReplicaCreated','RevisionReady') | summarize events = count() by ContainerAppName_s, Reason_s", "table"),
        panel("cpu", "CPU and memory per app", f"AzureMetrics {T} | where ResourceProvider == 'MICROSOFT.APP' and MetricName in ('UsageNanoCores','WorkingSetBytes','Replicas','RestartCount') | summarize value = avg(Average) by bin(TimeGenerated, 5m), Resource, MetricName", "timechart"),
        panel("avail", "Availability tests (2 locations)", f"AppAvailabilityResults {T} | summarize success_pct = 100.0 * countif(Success == true) / count() by bin(TimeGenerated, 5m), Location", "timechart"),
        panel("revisions", "Deployment revisions", f"ContainerAppSystemLogs_CL {T} | where Reason_s in ('RevisionReady','RevisionDeactivating','RevisionUpdate') | project TimeGenerated, ContainerAppName_s, RevisionName_s, Reason_s | order by TimeGenerated desc", "table"),
        text("**Application map:** open Application Insights > Application map for the live dependency graph of gateway, services, agents and Service Bus."),
    ]),
    "2-api-dependency-performance": ("API and Dependency Performance (engineers)", [
        panel("slow", "Top slow operations", f"AppRequests {T} {SVC} | summarize p95 = percentile(DurationMs, 95), calls = count() by AppRoleName, Name | top 15 by p95 desc"),
        panel("codes", "Error codes by operation", f"AppRequests {T} {SVC} | where toint(ResultCode) >= 400 | summarize count() by Name, ResultCode | order by count_ desc"),
        panel("db", "Database query duration", f"AppDependencies {T} {SVC} | where Type in ('postgresql','SQL','sqlite') or Name startswith 'SELECT' or Name startswith 'INSERT' | summarize p95 = percentile(DurationMs, 95), calls = count() by bin(TimeGenerated, 5m), AppRoleName", "timechart"),
        panel("pgconn", "PostgreSQL connections and CPU", f"AzureMetrics {T} | where ResourceProvider == 'MICROSOFT.DBFORPOSTGRESQL' and MetricName in ('active_connections','cpu_percent') | summarize avg(Average) by bin(TimeGenerated, 5m), MetricName", "timechart"),
        panel("redis", "Redis hit rate (optional cache)", f"AzureMetrics {T} | where ResourceProvider == 'MICROSOFT.CACHE' and MetricName in ('cachehits','cachemisses') | summarize v = sum(Total) by MetricName | evaluate pivot(MetricName, sum(v)) | extend hit_rate = todouble(cachehits) / (cachehits + cachemisses)", "tiles"),
        panel("deps", "Outbound dependency failures", f"AppDependencies {T} {SVC} | where Success == false | summarize failures = count() by AppRoleName, Target, ResultCode | order by failures desc"),
        panel("circuit", "Circuit-breaker events", f"AppTraces {T} {SVC} | where tostring(Properties.event) startswith 'circuit.' | project TimeGenerated, AppRoleName, event = tostring(Properties.event), dependency = tostring(Properties.dependency)"),
    ]),
    "3-clinical-operations": ("Clinical Operations (administrator, managers)", [
        panel("booked", "Appointments booked by channel", f"AppMetrics {T} | where Name == 'sh.appointments.booked' | summarize booked = sum(Sum) by bin(TimeGenerated, 1h), channel = tostring(Properties.channel)", "barchart"),
        panel("noshow", "No-show rate by department", f"""
AppMetrics {T} | where Name in ('sh.appointments.booked','sh.appointments.noshow')
| summarize v = sum(Sum) by Name, department = tostring(Properties.department)
| evaluate pivot(Name, sum(v)) | extend no_show_rate = round(100.0 * todouble(['sh.appointments.noshow']) / todouble(['sh.appointments.booked']), 1)"""),
        panel("wait", "OPD wait time by department (avg minutes)", f"AppMetrics {T} | where Name == 'sh.opd.wait_ms' | summarize avg_wait_min = sum(Sum) / sum(ItemCount) / 60000.0 by bin(TimeGenerated, 1h), department = tostring(Properties.department)", "timechart"),
        panel("tat", "Lab turnaround (avg minutes) by test group", f"AppMetrics {T} | where Name == 'sh.lab.turnaround_ms' | summarize avg_min = sum(Sum) / sum(ItemCount) / 60000.0 by bin(TimeGenerated, 1h), test_group = tostring(Properties.test_group)", "timechart"),
        panel("crit", "Critical alerts and acknowledgement", f"AppMetrics {T} | where Name == 'sh.lab.critical_alerts' | summarize alerts = sum(Sum) by status = tostring(Properties.status)", "piechart"),
        panel("beds", "Bed occupancy by ward", f"AppMetrics {T} | where Name == 'sh.beds.occupancy_ratio' | summarize occupancy = max(Max) by bin(TimeGenerated, 15m), ward = tostring(Properties.ward)", "timechart"),
        panel("stock", "Stock alerts by category", f"AppMetrics {T} | where Name == 'sh.pharmacy.stock_low' | summarize alerts = sum(Sum) by category = tostring(Properties.category)", "barchart"),
    ]),
    "4-messaging-workflow": ("Messaging and Workflow (engineers, SRE)", [
        panel("slo4", "SLO: events processed without dead-lettering (target 99.9 %)", f"""
AppMetrics {T} | where Name in ('sh.events.consumed','sh.events.dead_lettered') | summarize v = sum(Sum) by Name
| evaluate pivot(Name, sum(v)) | extend sli = round(100.0 * todouble(['sh.events.consumed']) / (todouble(['sh.events.consumed']) + todouble(['sh.events.dead_lettered'])), 3), target = 99.9""", "tiles", "100"),
        panel("active", "Active and dead-letter messages per entity", f"AzureMetrics {T} | where ResourceProvider == 'MICROSOFT.SERVICEBUS' and MetricName in ('ActiveMessages','DeadletteredMessages') | summarize max(Maximum) by bin(TimeGenerated, 5m), MetricName", "timechart"),
        panel("pubcon", "Publish versus consume rate", f"AppMetrics {T} | where Name in ('sh.events.published','sh.events.consumed') | summarize v = sum(Sum) by bin(TimeGenerated, 5m), Name", "timechart"),
        panel("lat", "Event end-to-end latency (max ms) - oldest-message proxy", f"AppMetrics {T} | where Name == 'sh.events.latency_ms' | summarize max_ms = max(Max), avg_ms = sum(Sum)/sum(ItemCount) by bin(TimeGenerated, 5m), event_type = tostring(Properties.event_type)", "timechart"),
        panel("dlq", "Dead-lettered by event type", f"AppMetrics {T} | where Name == 'sh.events.dead_lettered' | summarize dead = sum(Sum) by event_type = tostring(Properties.event_type), service = tostring(Properties.service)"),
        panel("outbox", "Outbox publish failures (backlog building)", f"AppTraces {T} {SVC} | where tostring(Properties.event) == 'event.publish_failed' | summarize failures = count() by bin(TimeGenerated, 5m), AppRoleName", "timechart"),
        panel("saga", "Admission saga progress", f"""
AppTraces {T} | where tostring(Properties.event) == 'event.consumed'
| extend event_type = tostring(Properties.event_type), cid = tostring(Properties.correlation_id)
| where event_type in ('PatientAdmitted','PatientDischarged','InvoiceGenerated','AdmissionCancelled')
| summarize steps = make_set(event_type) by cid
| extend stage = case(steps has 'AdmissionCancelled', 'compensated', steps has 'InvoiceGenerated', 'invoiced', steps has 'PatientDischarged', 'discharged', 'admitted')
| summarize sagas = count() by stage""", "piechart"),
    ]),
    "5-agents-llm": ("Agents and LLM (tech lead, AI engineers)", [
        panel("runs", "Runs by agent and status", f"AppMetrics {T} | where Name == 'sh.agent.runs' | summarize runs = sum(Sum) by agent = tostring(Properties.agent), status = tostring(Properties.status)", "barchart"),
        panel("dur", "Agent duration (avg / max ms)", f"AppMetrics {T} | where Name == 'sh.agent.duration_ms' | summarize avg_ms = sum(Sum)/sum(ItemCount), max_ms = max(Max) by agent = tostring(Properties.agent)"),
        panel("p95span", "Agent run p50 / p95 from spans", f"AppDependencies {T} | where Name == 'agent.run' | summarize p50 = percentile(DurationMs, 50), p95 = percentile(DurationMs, 95) by agent = tostring(Properties.agent)"),
        panel("blocks", "Guardrail blocks by rule", f"AppMetrics {T} | where Name == 'sh.agent.guardrail_blocks' | summarize blocks = sum(Sum) by rule = tostring(Properties.rule), agent = tostring(Properties.agent)", "barchart"),
        panel("appr", "Approvals and approval wait", f"AppMetrics {T} | where Name in ('sh.agent.approvals','sh.agent.approval_wait_ms') | summarize total = sum(Sum), n = sum(ItemCount) by Name, agent = tostring(Properties.agent), outcome = tostring(Properties.outcome) | extend avg_wait_min = iff(Name == 'sh.agent.approval_wait_ms', total / n / 60000.0, real(null))"),
        panel("tokens", "Tokens and estimated cost per agent per day", f"""
let price = dynamic({{"prompt": 0.00015, "completion": 0.0006}});
AppMetrics {T} | where Name == 'sh.llm.tokens'
| summarize tokens = sum(Sum) by agent = tostring(Properties.agent), kind = tostring(Properties.kind), day = bin(TimeGenerated, 1d)
| extend est_cost_usd = tokens / 1000.0 * todouble(price[kind])
| summarize tokens = sum(tokens), est_cost_usd = round(sum(est_cost_usd), 4) by agent, day"""),
        panel("llm", "Model latency and 429 rate", f"""
AppDependencies {T} | where Name == 'llm.call'
| summarize p95_ms = percentile(DurationMs, 95), calls = count(), r429 = countif(tostring(Properties["error.code"]) == '429') by bin(TimeGenerated, 15m)
| extend rate_429_pct = 100.0 * r429 / calls""", "timechart"),
        panel("rag", "RAG latency and empty-result rate", f"AppDependencies {T} | where Name == 'rag.retrieve' | summarize p95_ms = percentile(todouble(Properties.latency_ms), 95), empty_pct = 100.0 * countif(toint(Properties.hits) == 0) / count(), calls = count()"),
    ]),
    "6-security-audit": ("Security and Audit (security, compliance) - restricted access", [
        panel("fail", "Failed logins and token errors", f"AppMetrics {T} | where Name == 'sh.auth.failures' | summarize failures = sum(Sum) by bin(TimeGenerated, 15m), reason = tostring(Properties.reason)", "timechart"),
        panel("403", "403 by role and service", f"AppTraces {T} | where tostring(Properties.event) == 'access.denied' | summarize denied = count() by role = tostring(Properties.user_role), AppRoleName, reason = tostring(Properties.reason)"),
        panel("restricted", "Access to restricted records by role", f"AppTraces {T} | where tostring(Properties.event) == 'audit.access' | summarize accesses = count() by role = tostring(Properties.user_role), resource = tostring(Properties.resource_type), action = tostring(Properties.action)"),
        panel("afterhours", "After-hours access (outside 08:00-20:00 IST)", f"AppTraces {T} | where tostring(Properties.event) == 'audit.access' | extend h = hourofday(datetime_utc_to_local(TimeGenerated, 'Asia/Kolkata')) | where h < 8 or h >= 20 | summarize accesses = count() by role = tostring(Properties.user_role), bin(TimeGenerated, 1h)", "barchart"),
        panel("unusual", "Unusual access volume (per role, vs 7-day hourly baseline)", f"""
let baseline = AppTraces | where TimeGenerated between (ago(8d) .. ago(1d)) and tostring(Properties.event) == 'audit.access'
  | summarize per_hour = count() / 168.0 by role = tostring(Properties.user_role);
AppTraces {T} | where tostring(Properties.event) == 'audit.access'
| summarize now = count() by role = tostring(Properties.user_role), bin(TimeGenerated, 1h)
| join kind=leftouter baseline on role | extend ratio = now / max_of(per_hour, 1.0) | where ratio > 3"""),
        panel("volume", "Audit event volume", f"AppTraces {T} | where tostring(Properties.audit) == 'true' or tostring(Properties.event) startswith 'audit.' | summarize events = count() by bin(TimeGenerated, 1h)", "timechart"),
    ]),
}


def main() -> None:
    OUT.mkdir(exist_ok=True)
    for key, (title, items) in DASHBOARDS.items():
        wb = {"version": "Notebook/1.0", "items": [text(f"# {title}\nSmart Hospital Platform - synthetic data only. Telemetry is pseudonymised."), PARAMS, *items],
              "fallbackResourceIds": ["{workspace}"],
              "$schema": "https://github.com/Microsoft/Application-Insights-Workbooks/blob/master/schema/workbook.json"}
        (OUT / f"{key}.json").write_text(json.dumps(wb, indent=2))
        print(f"{key}.json  ({len(items)} panels)")


if __name__ == "__main__":
    main()
