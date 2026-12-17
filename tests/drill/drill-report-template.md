# Incident drill report

Local run on 17 December 2026 (Docker Compose stack + Prometheus / Grafana / Kibana add-on).
Times are IST (UTC+05:30); UTC is in `tests/drill/drill-times.log`. Commands: `tests/drill/run-local-drills.ps1`.

| # | Fault | Injected at | Alert fired at | Detection (min) | Diagnosed at | Recovered at | Alert(s) | Screenshots |
|---|---|---|---|---|---|---|---|---|
| 1 | Stop Lab Service | 20:58:35 | no local alert (scenario s3 failed 20:58:41) | 0.1 (by synthetic test, not alert) | 21:04:46 | 21:05:13 (s3 PASS) | none locally (Azure: Lab backlog age, SH 4) | 25, 26, 27 |
| 2 | Slow appointment DB | Azure only | | | | | | |
| 3 | Wrong AOAI deployment | Azure only | | | | | | |
| 4 | Forged tokens | 21:06:10 (40 requests); repeated 21:08:03 (20) | 21:08:18 | 2.1 from first injection (0.25 from repeat) | 21:08:18 | n/a (no data returned; nothing to recover) | SuspiciousAccess (reason=invalid_token) | 28, 29, 30 |
| 5 | Malformed event | 21:06:54 (2 messages on `lab-events`) | 21:07:18 | 0.4 | 21:07:25 (Kibana `event.dead_lettered`) | n/a (poison messages parked; other traffic unaffected) | DeadLetterMessages | 31, 32, 33 |

Target: time to detect <= 5 minutes (SLO). Note what monitoring caught or missed for each.

## What monitoring caught or missed

**Drill 1, lab service stopped.**
- Caught: scenario s3 failed within 6 s. The gateway logs in Kibana showed `GET /lab/v1/lab/orders -> 503` while the EMR order was accepted (201), and lab-service stopped logging.
- No data was lost: the `LabOrdered` event stayed in the Redis stream and was processed when lab-service restarted, and s3 passed again.
- Missed: there is no local Prometheus rule for consumer backlog age or for a service that stops exporting metrics. Only the collector itself is covered by `ServiceDown`.

**Drill 4, forged tokens.**
- Every request returned 401 and no data was returned.
- Missed at first: the 40 requests at 21:06:10 did not fire the alert. They were the first `invalid_token` failures since the gateway started, so the `sh_auth_failures_total{reason="invalid_token"}` series was born at 40, and `increase()` treats a new series' first value as zero.
- Caught: the repeated burst at 21:08:03 fired SuspiciousAccess 15 s later.
- Fix: pre-create the counter at 0 for each known reason when the gateway starts.

**Drill 5, malformed events.**
- Caught: each of the four consumers of `lab-events` (emr, billing, notification, orchestrator) dead-lettered each message straight away, with `JSONDecodeError` or `ValidationError`.
- DeadLetterMessages fired after 24 s.
- It fired on the first burst because the two messages landed in different metric-export intervals, so the counter rose between scrapes.
- A single poison message after a restart could still be missed, for the same reason as drill 4.
