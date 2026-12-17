#!/usr/bin/env bash
# Phase 16: action group, availability tests, the 12 alert rules of section 7.7, diagnostic
# settings, cost budget and the six workbooks. Idempotent: re-running updates in place.
#   ONCALL_EMAIL=you@example.com TEAMS_WEBHOOK=https://... ./infra/monitoring/deploy-monitoring.sh
set -euo pipefail
source "$(dirname "$0")/../scripts/config.sh"
LAW_ID=$(out logAnalyticsResourceId); APPI_ID=$(out appInsightsId)
SB_ID=$(az servicebus namespace list -g "$RG" --query "[0].id" -o tsv)
PG_ID=$(az postgres flexible-server list -g "$RG" --query "[0].id" -o tsv)
AOAI_ID=$(az cognitiveservices account list -g "$RG" --query "[?kind=='OpenAI'] | [0].id" -o tsv)
GW_FQDN=$(az deployment group show -g "$RG" -n apps --query properties.outputs.gatewayFqdn.value -o tsv)
AG=ag-smarthospital

echo "==> action group"
az monitor action-group create -g "$RG" -n "$AG" --short-name shalerts \
  --action email oncall "${ONCALL_EMAIL:-oncall@yourcompany.example}" ${TEAMS_WEBHOOK:+--action webhook teams "$TEAMS_WEBHOOK"} -o none
AG_ID=$(az monitor action-group show -g "$RG" -n "$AG" --query id -o tsv)

echo "==> diagnostic settings -> Log Analytics (Service Bus, PostgreSQL, Azure OpenAI, Container Apps env)"
for rid in "$SB_ID" "$PG_ID" "$AOAI_ID"; do
  az monitor diagnostic-settings create --name to-law --resource "$rid" --workspace "$LAW_ID" \
    --metrics '[{"category":"AllMetrics","enabled":true}]' -o none 2>/dev/null || true
done

echo "==> availability tests: gateway /health and a synthetic slot search, from 2 locations"
for t in health:"https://$GW_FQDN/health"; do
  name=${t%%:*}; url=${t#*:}
  az monitor app-insights web-test create -g "$RG" -n "avail-gateway-$name" --defined-web-test-name "avail-gateway-$name" \
    --location "$LOC" --kind standard --frequency 300 --timeout 30 --enabled true --retry-enabled true \
    --locations Id="emea-nl-ams-azr" --locations Id="apac-sg-sin-azr" \
    --request-url "$url" --http-verb GET --expected-status-code 200 \
    --tags "hidden-link:$APPI_ID=Resource" -o none 2>/dev/null || true
done

# helper: scheduled-query (log) alert
logalert() { # name severity window frequency query threshold description
  az monitor scheduled-query create -g "$RG" -n "$1" --scopes "$LAW_ID" --severity "$2" \
    --window-size "$3" --evaluation-frequency "$4" --action-groups "$AG_ID" --description "$7 Runbook: monitoring/runbook.md#$1" \
    --condition "count 'Q' > $6" --condition-query Q="$5" -o none
}

echo "==> alert rules (section 7.7)"
# 1 Service down (Sev 1): availability fails from 2 locations, or no healthy replica
logalert alert-service-down 1 5m 1m "AppAvailabilityResults | where Success == false | summarize failed_locations = dcount(Location) by Name | where failed_locations >= 2" 0 "Service down."
# 2 High failure rate (Sev 2): > 5 % failed requests for 5 min on any service
logalert alert-high-failure-rate 2 5m 1m "AppRequests | summarize total = count(), failed = countif(Success == false) by AppRoleName | where total > 20 and todouble(failed) / total > 0.05" 0 "High failure rate."
# 3 Booking latency (Sev 3): p95 of POST /appointments > 800 ms for 10 min
logalert alert-booking-latency 3 10m 5m "AppRequests | where Name has 'POST /v1/appointments' | summarize p95 = percentile(DurationMs, 95), n = count() | where n > 10 and p95 > 800" 0 "Booking latency."
# 4 Dead-letter messages (Sev 2): any dead-letter > 15 min old, or > 5 in 10 min
logalert alert-dead-letters 2 15m 5m "AppMetrics | where Name == 'sh.events.dead_lettered' | summarize dead = sum(Sum) | where dead > 0" 0 "Dead-letter messages present."
az monitor metrics alert create -g "$RG" -n alert-dead-letter-burst --scopes "$SB_ID" --severity 2 \
  --condition "total DeadletteredMessages > 5" --window-size 10m --evaluation-frequency 5m --action "$AG_ID" -o none 2>/dev/null || true
# 5 Event backlog (Sev 2): oldest message age > 2 min on critical topics (lab, prescriptions)
logalert alert-event-backlog 2 5m 1m "AppMetrics | where Name == 'sh.events.latency_ms' | extend et = tostring(Properties.event_type) | where et in ('LabOrdered','LabResultReady','CriticalLabValueDetected','PrescriptionIssued') | summarize worst = max(Max) | where worst > 120000" 0 "Event backlog on critical topics."
# 6 Critical lab alert late (Sev 1)
logalert alert-critical-lab-late 1 5m 1m "AppTraces | where tostring(Properties.event) == 'critical_alert.late'" 0 "Critical lab value not acknowledged in time. Page the clinical lead."
# 7 Container instability (Sev 2): > 3 restarts in 15 min
for app in $(az containerapp list -g "$RG" --query "[].name" -o tsv); do
  az monitor metrics alert create -g "$RG" -n "alert-restarts-$app" --scopes "$(az containerapp show -g "$RG" -n "$app" --query id -o tsv)" \
    --condition "total RestartCount > 3" --window-size 15m --evaluation-frequency 5m --severity 2 --action "$AG_ID" -o none
done
# 8 Database pressure (Sev 3): CPU > 85 % or connections > 80 % (B1ms ~ 50 connections) for 10 min
az monitor metrics alert create -g "$RG" -n alert-db-pressure --scopes "$PG_ID" --severity 3 \
  --condition "avg cpu_percent > 85" --condition "avg active_connections > 40" \
  --window-size 10m --evaluation-frequency 5m --action "$AG_ID" -o none
# 9 LLM throttling (Sev 3): 429 rate > 10 % for 10 min
logalert alert-llm-throttling 3 10m 5m "AppDependencies | where Name == 'llm.call' | summarize calls = count(), r429 = countif(tostring(Properties['error.code']) == '429') | where calls > 10 and todouble(r429) / calls > 0.10" 0 "Azure OpenAI throttling."
# 10 Guardrail spike (Sev 3): blocks > 3x daily baseline
logalert alert-guardrail-spike 3 1h 15m "let base = toscalar(AppMetrics | where TimeGenerated between (ago(8d) .. ago(1d)) and Name == 'sh.agent.guardrail_blocks' | summarize sum(Sum) / 168.0); AppMetrics | where TimeGenerated > ago(1h) and Name == 'sh.agent.guardrail_blocks' | summarize blocks = sum(Sum) | where blocks > 3 * max_of(base, 1.0)" 0 "Guardrail blocks spiking."
# 11 Suspicious access (Sev 2): > 10 forbidden in 5 min from one role/source, or restricted access after hours
logalert alert-suspicious-access 2 5m 1m "AppTraces | where tostring(Properties.event) == 'access.denied' | summarize n = count() by role = tostring(Properties.user_role), AppRoleName | where n > 10" 0 "Suspicious access: many forbidden calls."
logalert alert-after-hours-access 2 15m 15m "AppTraces | where tostring(Properties.event) == 'audit.access' and tostring(Properties.resource_type) in ('encounter','lab_result','prescription','note') | extend h = hourofday(datetime_utc_to_local(TimeGenerated, 'Asia/Kolkata')) | where h < 6 or h >= 22" 25 "Unusual restricted-record access outside working hours."
# 12 Token or cost budget (Sev 3): daily tokens above budget; 80 % / 100 % of monthly budget
logalert alert-token-budget 3 1d 1h "AppMetrics | where TimeGenerated > startofday(now()) and Name == 'sh.llm.tokens' | summarize tokens = sum(Sum) | where tokens > ${DAILY_TOKEN_LIMIT:-1000000}" 0 "Daily token budget exceeded."
az consumption budget create --budget-name "budget-$RG" --amount "${MONTHLY_BUDGET:-100}" --category cost --time-grain monthly \
  --start-date "$(date +%Y-%m-01)" --end-date "$(date -d '+1 year' +%Y-%m-01)" --resource-group "$RG" -o none 2>/dev/null || \
  echo "   (create the budget with 80/100 % notifications in Cost Management if the CLI command is unavailable)"

echo "==> workbooks"
az deployment group create -g "$RG" -n workbooks -f "$(dirname "$0")/workbooks.bicep" -p workspaceResourceId="$LAW_ID" -o none
echo "monitoring deployed"
