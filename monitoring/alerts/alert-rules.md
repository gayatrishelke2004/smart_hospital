# Alert rules (section 7.7) - as deployed by infra/monitoring/deploy-monitoring.sh

| Alert | Type | Condition | Window / frequency | Severity |
|---|---|---|---|---|
| alert-service-down | log | availability test failed from >= 2 locations | 5 m / 1 m | 1 |
| alert-high-failure-rate | log | failed / total > 5 % (total > 20) per service | 5 m / 1 m | 2 |
| alert-booking-latency | log | p95 POST /v1/appointments > 800 ms | 10 m / 5 m | 3 |
| alert-dead-letters | log | any `sh.events.dead_lettered` | 15 m / 5 m | 2 |
| alert-dead-letter-burst | metric | Service Bus DeadletteredMessages > 5 | 10 m / 5 m | 2 |
| alert-event-backlog | log | event age > 2 min on lab / prescription events | 5 m / 1 m | 2 |
| alert-critical-lab-late | log | `critical_alert.late` logged | 5 m / 1 m | 1 |
| alert-restarts-<app> | metric | RestartCount > 3 | 15 m / 5 m | 2 |
| alert-db-pressure | metric | PG cpu > 85 % or connections > 40 | 10 m / 5 m | 3 |
| alert-llm-throttling | log | 429 > 10 % of llm.call spans | 10 m / 5 m | 3 |
| alert-guardrail-spike | log | blocks last hour > 3x 7-day hourly baseline | 1 h / 15 m | 3 |
| alert-suspicious-access | log | > 10 access.denied per role/service | 5 m / 1 m | 2 |
| alert-after-hours-access | log | > 25 restricted-record reads 22:00-06:00 IST | 15 m / 15 m | 2 |
| alert-token-budget | log + budget | daily tokens > limit; 80 / 100 % monthly budget | 1 d / 1 h | 3 |

All alerts go to action group `ag-smarthospital` (email + optional Teams webhook) and link to `monitoring/runbook.md`.
