# Runbook - Smart Hospital Platform

Every alert in section 7.7 links here (`#<alert-name>`). Each entry: what it means, how to confirm, how to mitigate, who to escalate to. Telemetry is pseudonymised: follow a case with `patient_ref` and `correlation_id`, never with names.

**First five minutes for any alert**
1. Open the alert, note the time window and the affected `AppRoleName`.
2. Open workbook **SH 1 Platform and Service Health** with that time range. Check failure rate, p95 and restarts.
3. Open Application Insights > **Failures**. Group by `error.code` (taxonomy in [error_catalogue.md](error_catalogue.md)). Open one sample operation in the **end-to-end transaction** view.
4. Check whether a deployment happened: workbook SH 1 > *Deployment revisions*, or `az containerapp revision list -g $RG -n <app> -o table`.
5. Post in the incident channel: alert, impact, owner, next update time.

---

## alert-service-down
**Severity 1.** The gateway availability test failed from two locations, or an app has no healthy replica.
- **Confirm:** SH 1 > *Availability tests*; `az containerapp replica list -g $RG -n <app>`; application map shows the red node.
- **Mitigate:** if a new revision is live, roll back: `az containerapp ingress traffic set -g $RG -n <app> --revision-weight <previous>=100`. Otherwise restart (`az containerapp revision restart`) and scale up (`az containerapp update --min-replicas 2`).
- **Escalate:** service owner; platform owner if the environment itself is unhealthy.

## alert-high-failure-rate
**Severity 2.** More than 5 % of requests failed for 5 minutes on a service.
- **Confirm:** query `15-what-failed-last-hour.kql`; look at the top `error.code`. `DEP_*` means a downstream service; `DB_ERROR` means the database; `AUTH_*` spikes go to *alert-suspicious-access*.
- **Mitigate:** roll back a bad revision; restart; if a dependency is down, its circuit breaker opens and the service degrades (appointment booking falls back to the slot cache).
- **Escalate:** service owner.

## alert-booking-latency
**Severity 3.** p95 of `POST /v1/appointments` above 800 ms for 10 minutes (SLO: 95 % under 800 ms).
- **Confirm:** SH 2 > *Top slow operations*, *Database query duration*. Open a slow trace: is the time in `db.query`, in the call to doctor-staff, or in the app?
- **Mitigate:** slow SQL -> check `pg` CPU/connections (alert-db-pressure); scale appointment-service; if doctor-staff is slow, check its replicas.
- **Escalate:** service owner.

## alert-dead-letters
**Severity 2.** A message is on a dead-letter queue (more than 15 minutes old) or more than 5 arrived in 10 minutes.
- **Confirm:** SH 4 > *Dead-lettered by event type*; `GET /v1/admin/failed-work` on the consuming service (role sre). Is it one bad message (poison: `EVENT_DEAD_LETTER`, malformed envelope) or a broken consumer (many, same type, `max delivery count`)?
- **Mitigate:** fix the consumer or the data, deploy, then replay: `POST /v1/admin/failed-work/{id}/redrive`. Consumers are idempotent, so replays never double-apply.
- **Escalate:** service owner of the consumer.

## alert-event-backlog
**Severity 2.** Event age above 2 minutes on critical topics (lab, prescriptions).
- **Confirm:** SH 4 > *Event end-to-end latency*, *Active messages*. Are consumers running? (`az containerapp replica list`). Slow database?
- **Mitigate:** scale consumers; fix the slow query; temporarily pause producers only if needed.
- **Escalate:** platform owner.

## alert-critical-lab-late
**Severity 1 - patient safety.** A `CriticalLabValueDetected` alert was not acknowledged within the target time.
- **Confirm:** trace the event from lab-service -> notification-service and orchestrator -> lab-results agent using `03-follow-business-flow.kql` with the correlation id. Check `GET /v1/lab/critical?status=late` (doctor/admin).
- **Mitigate:** **call the ordering doctor / on-call doctor by phone now.** Re-send the page (`POST /v1/notifications` with key `critical:<alert_id>` is idempotent; use a new key if the first never left). Then fix the failing hop.
- **Escalate:** clinical lead AND service owner.

## alert-restarts-*
**Severity 2.** More than 3 restarts in 15 minutes.
- **Confirm:** SH 1 > *Replicas and restarts*; `az containerapp logs show -g $RG -n <app> --type system`. Look for OOM, failing probes, `CONFIG_ERROR` (missing secret), image pull errors (managed identity lacks AcrPull).
- **Mitigate:** roll back; fix configuration / Key Vault reference; raise memory.
- **Escalate:** service owner.

## alert-db-pressure
**Severity 3.** PostgreSQL CPU above 85 % or connections above 80 % for 10 minutes.
- **Confirm:** SH 2 > *PostgreSQL connections and CPU*; slow `db.query` spans; long-running queries (`pg_stat_activity`).
- **Mitigate:** stop the runaway query; reduce replicas temporarily (each holds a pool); scale the server tier.
- **Escalate:** platform owner.

## alert-llm-throttling
**Severity 3.** Azure OpenAI 429 rate above 10 % for 10 minutes.
- **Confirm:** SH 5 > *Model latency and 429 rate*; `sh.llm.errors` by code; deployment quota in the Azure OpenAI resource.
- **Mitigate:** reduce agent parallelism (`maxReplicas`), raise capacity, lower `MAX_TOKENS_PER_REQUEST`. Booking keeps working through the rule-based path; the concierge uses deterministic parsing when the model is unavailable.
- **Escalate:** platform owner.

## alert-guardrail-spike
**Severity 3.** Guardrail blocks above 3x the baseline.
- **Confirm:** SH 5 > *Guardrail blocks by rule*. `prompt_injection` spike -> possible attack; `red_flag` spike -> genuine clinical surge or a rule that is too broad; `diagnosis_language` -> model drift after a prompt change.
- **Mitigate:** attack -> rate-limit or block the source at APIM; regression -> roll back the agent revision and re-run `python -m agents.evaluation.run_eval`.
- **Escalate:** AI tech lead; security contact for attacks.

## alert-suspicious-access / alert-after-hours-access
**Severity 2.** More than 10 forbidden accesses in 5 minutes from one role/source, or restricted records accessed at unusual hours.
- **Confirm:** SH 6; who (subject in the audit store), which role, which resources, when. Audit records are in each service's `audit_log` table and the audit sink.
- **Mitigate:** disable the account (identity service) or block the source at APIM; review the audit log; confirm no data was returned (403 responses carry no data).
- **Escalate:** security contact.

## alert-token-budget
**Severity 3.** Daily token use or cost above budget.
- **Confirm:** SH 5 > *Tokens and estimated cost*; which agent grew?
- **Mitigate:** lower `DAILY_TOKEN_BUDGET` for that agent (agents then fall back to rules), find loops or oversized prompts.
- **Escalate:** tech lead.

---

## Incident drill (Phase 16 step 5)
Run each scenario in `tests/drill/`, and record in `tests/drill/drill-report-template.md`: time injected, time the alert fired (detection), time diagnosed, time recovered, screenshots (alert, dashboard, trace).

| # | Fault | Script | Expected alert |
|---|---|---|---|
| 1 | Stop the Lab Service | `01-stop-lab-service.sh` | alert-event-backlog, alert-dead-letters, alert-high-failure-rate (EMR calls) |
| 2 | Slow appointment database | `02-slow-appointment-db.sh` | alert-booking-latency, alert-db-pressure |
| 3 | Wrong Azure OpenAI deployment for the concierge | `03-wrong-aoai-deployment.sh` | agent failures in SH 5; friendly fallback message |
| 4 | 20 requests with expired / forged tokens | `04-forged-tokens.py` | alert-suspicious-access |
| 5 | Malformed event on a topic | `05-malformed-event.py` | alert-dead-letters |

Post-incident review: `tests/drill/post-incident-review-template.md`.
