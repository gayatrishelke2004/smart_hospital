# Evidence - Smart Hospital Platform, Milestone 3

Local run on 17 December 2026 (Windows, Docker Desktop, 24 containers + Prometheus / Grafana / Elasticsearch / Kibana / Filebeat).
All data is synthetic. Drill times: `tests/drill/drill-times.log`, `tests/drill/drill-report-template.md`.

| # | File | Caption |
|---|---|---|
| 01 | 01-docker-compose-ps.png | All containers running and healthy |
| 02 | 02-gateway-health.png | API gateway health check |
| 03 | 03-unit-tests-pass.png | Unit, contract and agent test suites passing |
| 04 | 04-e2e-scenarios-all-pass.png | End-to-end scenarios 1-5 all PASS against the local stack |
| 05 | 05-agent-evaluation-report.png | Agent evaluation: 450 cases, every set meets its target |
| 06 | 06-chat-booking-proposal.png | Concierge agent proposes a booking and waits for confirmation |
| 07 | 07-chat-booking-confirmed.png | Booking confirmed by the patient, appointment created (channel `agent`) |
| 08 | 08-jaeger-trace-booking-orchestrator.png | Jaeger: one booking traced through gateway, orchestrator, agent, MCP and appointment service |
| 09 | 09-jaeger-trace-critical-lab.png | Jaeger: critical lab value traced from result entry to doctor page |
| 10 | 10-jaeger-trace-emr-event-consume.png | Jaeger: emr-service consuming an event (`event.consume` span) |
| 11 | 11-logs-follow-correlation-id.png | Logs: one correlation id followed across services |
| 12 | 12-logs-structured-json-no-pii.png | Logs: structured JSON, personal data masked |
| 13 | 13-logs-audit-access.png | Logs: audit records for patient-record access |
| 14 | 14-grafana-overview-platform.png | Grafana: platform overview (requests, latency, errors) |
| 15 | 15-grafana-clinical-operations.png | Grafana: clinical operations (bookings, lab turnaround, critical alerts, beds) |
| 16 | 16-grafana-messaging-events.png | Grafana: events published / consumed / dead-lettered |
| 17 | 17-grafana-agents-llm.png | Grafana: agent runs, guardrail blocks, approvals |
| 18 | 18-grafana-datasources.png | Grafana: Prometheus data source provisioned |
| 19 | 19-prometheus-targets-up.png | Prometheus: scrape targets up |
| 20 | 20-prometheus-alert-rules.png | Prometheus: six alert rules loaded |
| 21 | 21-kibana-discover-all-logs.png | Kibana: Smart Hospital logs (structured JSON from all services, via Filebeat) |
| 22 | 22-kibana-correlation-id-search.jpg | Kibana: one booking request (c-e2e-38222610) followed across concierge agent, doctor-staff, appointment and notification services |
| 23 | 23-kibana-errors.jpg | Kibana: warnings and errors with error codes (AUTH_INVALID, NOT_FOUND, critical lab values) |
| 24 | 24-kibana-privacy-check-no-hits.jpg | Kibana: privacy check - no patient names in 7 days of logs |
| 25 | 25-drill1-lab-stopped-s3-fails.png | Drill 1: lab service stopped, scenario s3 fails |
| 26 | 26-drill1-kibana-lab-503.jpg | Drill 1: Kibana shows the lab order accepted (201) but the lab work list returning 503 |
| 27 | 27-drill1-lab-restarted-s3-passes.png | Drill 1: lab service restarted, queued order processed, s3 PASS |
| 28 | 28-drill4-forged-tokens-401.png | Drill 4: forged and expired tokens all rejected with 401, no data returned |
| 29 | 29-drill4-prometheus-suspiciousaccess-firing.jpg | Drill 4: SuspiciousAccess alert firing (reason=invalid_token) |
| 30 | 30-drill4-grafana-auth-failures-spike.png | Drill 4: Grafana "Auth failures by reason" spike |
| 31 | 31-drill5-malformed-event-sent.png | Drill 5: malformed messages published to `lab-events` |
| 32 | 32-drill5-prometheus-deadletter-firing.jpg | Drill 5: DeadLetterMessages alert firing 24 s after injection |
| 33 | 33-drill5-kibana-dead-lettered.jpg | Drill 5: malformed events dead-lettered by emr, billing, notification and orchestrator |
| 34 | 34-github-repo-structure.png | GitHub repository structure |
| 35 | 35-github-actions-ci-green.png | GitHub Actions CI green (lint, tests, Bicep build) |

Other files: `e2e-local-run.json` (full call log with correlation ids), `load-local-100users-60s.csv` (Locust results).

Azure: the deployment attempt and its blocker are in `azure-deploy-attempt-2026-12-17.log`; the target architecture is
`../azure-deployment-plan.png` (a plan, not a screenshot). Azure screenshots (36-63) will be added after the lab administrator
registers Microsoft.ApiManagement and Microsoft.ServiceBus on the subscription.
