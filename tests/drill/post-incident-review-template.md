# Post-incident review - Drill 1: Lab Service unavailable

**Date:** 17 December 2026  **Authors:** Milestone 3 team  **Severity:** Sev2 (drill, local environment, synthetic data)

## Summary
At 20:58:35 IST the lab service was stopped on purpose.

- For 6 minutes 38 seconds, doctors could still create encounters and lab orders: the EMR service accepted the order (201) and published `LabOrdered`.
- The lab work list was unavailable (the gateway returned 503 for `/lab/v1/lab/orders`), so lab technicians could not see or process orders.
- Orders were queued, not lost. The `LabOrdered` events stayed in the Redis stream (Service Bus in Azure).
- When the lab service restarted, it consumed the queued events, and the critical-value scenario (s3) passed end to end.
- No patient data was exposed and no events were dead-lettered.

## Timeline (IST, UTC+05:30)
| Time | Event |
|---|---|
| 20:58:35 | Fault injected: `docker compose stop lab-service` |
| 20:58:41 | Detected: synthetic scenario s3 failed ("timed out waiting for lab order") |
| 20:58:41 | Alert fired: none (no local rule for this failure mode, see below) |
| 21:04:46 | Diagnosis: in Kibana the gateway logged `GET /lab/v1/lab/orders` -> 503 after `POST /emr/.../orders` -> 201; lab-service had stopped logging; `docker compose ps` showed it exited |
| 21:05:08 | Mitigation applied: `docker compose start lab-service`, then 20 s for the consumer to catch up |
| 21:05:13 | Recovered: scenario s3 PASS (order received, result entered, critical value paged and acknowledged) |

Time to detect: 6 s (by synthetic test). Time to recover: 6 min 38 s, most of it the manual diagnosis and screenshot steps.

## Root cause
The lab service container was stopped, which was the injected fault.

The design limited the impact. Lab orders are delivered by event (outbox -> stream -> idempotent consumer), not by a synchronous call from EMR. EMR therefore kept working, and nothing was lost while the consumer was away.

## What monitoring caught
- Synthetic end-to-end scenario s3 failed within seconds.
- Kibana: the gateway `request.completed` logs showed 503 for lab routes. The same correlation ids showed the order creation succeeding.
- Logs and traces: lab-service had no logs or spans during the outage. After restart, its `event.consume` spans showed the queued `LabOrdered` events being processed.
- No personal data appeared in any log during the drill.

## What monitoring missed or delayed
- No local alert fired. Prometheus has no rule for consumer backlog age, for a missing service, or for a rise in 5xx at the gateway. In Azure, the Service Bus backlog-age and availability alerts cover this; locally, only a person or the synthetic test noticed.
- Related finding from drill 4: alerts based on `increase()` miss the first burst after a service starts, because a newly created counter series is not counted.

## Improvements (owner, due date)
| Action | Owner | Due |
|---|---|---|
| Add Prometheus rule on event latency / backlog: `histogram_quantile(0.95, sum by (le, service) (rate(sh_events_latency_ms_milliseconds_bucket[5m]))) > 30000` and an "absent metrics" rule per service (`absent_over_time(http_server_duration_milliseconds_count{service="lab-service"}[5m])`) | Platform team | 24 Dec 2026 |
| Add a gateway 5xx-rate alert per route (`http_server_duration_milliseconds_count` filtered to 5xx status codes) | Platform team | 24 Dec 2026 |
| Initialise security and dead-letter counters to 0 at service start so the first burst is counted | Platform team | 24 Dec 2026 |
| Run the synthetic scenarios every 5 minutes (Azure availability test / scheduled job) and alert on failure | Platform team | Azure deployment |
| Repeat the drill on Azure and record the Service Bus backlog-age alert timing | Platform team | Azure deployment |
