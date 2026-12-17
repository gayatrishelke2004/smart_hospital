# Local observability: Prometheus, Grafana, ELK (Kibana) and Jaeger

Optional add-on to the Docker stack. On Azure the same jobs are done by Application Insights, Log Analytics, Workbooks and Azure Monitor alerts.

## Start
```powershell
docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d
python tests\e2e\scenarios.py --gateway http://localhost:8080      # generate traffic
```
Give Docker Desktop about 3 GB more memory (Settings > Resources). Elasticsearch takes 1-2 minutes to start.

| Tool | URL | Signal | What to show |
|---|---|---|---|
| Grafana | http://localhost:3000 (admin / admin) | metrics | Dashboards > Smart Hospital > *Smart Hospital - Overview* (18 panels: API, clinical ops, events, agents, security) |
| Prometheus | http://localhost:9090 | metrics + alerts | *Alerts* tab: DeadLetterMessages, SuspiciousAccess, CriticalLabAlertLate, GuardrailSpike, AgentFailures, ServiceDown |
| Kibana | http://localhost:5601 | logs | Discover > data view *Smart Hospital logs* |
| Jaeger | http://localhost:16686 | traces | service `orchestrator` or `lab-service` > Find Traces |

Pipeline: services -> OpenTelemetry collector -> Prometheus (metrics, scraped from :8889) and Jaeger (traces); container stdout (JSON logs) -> Filebeat -> Elasticsearch -> Kibana. Grafana reads Prometheus, Jaeger and Elasticsearch.

## Useful queries

**Kibana (Discover, KQL)** - our JSON log fields are under `sh.`:
| Question | KQL |
|---|---|
| Follow one request across services | `sh.correlation_id : "c-e2e-1a2b3c4d"` |
| All errors | `sh.level : "ERROR"` |
| Forbidden / failed access | `sh.event : "access.denied"` |
| Audit trail of restricted data | `sh.event : "audit.access"` |
| Dead-lettered events | `sh.event : "event.dead_lettered"` |
| Guardrail blocks | `sh.event : "guardrail.blocked"` |
| One service | `container.name : *lab-service*` |
Privacy check (T9): search a synthetic patient name, e.g. `"Asha"` - expect no hits.

**Prometheus / Grafana Explore (PromQL)**
| Question | PromQL |
|---|---|
| Bookings by channel, last hour | `sum by (channel) (increase(sh_appointments_booked_total[1h]))` |
| Events consumed per minute | `sum(rate(sh_events_consumed_total[2m])) * 60` |
| Agent runs by status | `sum by (agent, status) (increase(sh_agent_runs_total[15m]))` |
| Auth failures | `sum by (reason) (increase(sh_auth_failures_total[5m]))` |
| p95 API latency | `histogram_quantile(0.95, sum by (service_name, le) (rate({__name__=~"http_server.*duration.*_bucket"}[5m])))` |

## Drills with these tools
| Drill | Command | Where it shows |
|---|---|---|
| Stop the lab service | `docker compose stop lab-service`, run scenario 3, then `docker compose start lab-service` | Kibana `sh.level:"ERROR"`; Grafana events panels; Jaeger broken trace |
| Forged tokens | `python tests\drill\04-forged-tokens.py --gateway http://localhost:8080` (run 2-3 times) | Prometheus alert *SuspiciousAccess*; Grafana *Auth failures* |
| Malformed events | `docker compose exec redis redis-cli XADD lab-events * body "not json"` | Prometheus alert *DeadLetterMessages*; Kibana `sh.event:"event.dead_lettered"` |

Metrics are exported every 10 s in this add-on; Prometheus alert rules evaluate every 15 s, so alerts appear within about 1 minute.

## Stop
```powershell
docker compose -f docker-compose.yml -f docker-compose.observability.yml down
```
