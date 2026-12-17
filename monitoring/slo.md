# Service level objectives (section 7.8)

| SLI | Target | Window | How it is measured | Shown on |
|---|---|---|---|---|
| Gateway availability (successful health checks) | 99.5 % | 30 days | `AppAvailabilityResults` success ratio | SH 1 tile |
| Booking API requests faster than 800 ms | 95 % | 30 days | `queries/17-slo-booking.kql` | SH 1 tile, alert-booking-latency |
| Booking requests succeeding (non-5xx) | 99 % | 30 days | `queries/17-slo-booking.kql` | SH 1 tile |
| Lab results delivered to EMR within 60 s of entry | 95 % | 7 days | `sh.events.latency_ms{event_type=LabResultReady}` consumed by emr-service | SH 4 |
| Critical lab alerts delivered to a doctor within 1 minute | 99 % | 7 days | critical alert `raised_at -> sent_at`; `sh.lab.critical_alerts{status}` | SH 3, alert-critical-lab-late |
| Events processed without dead-lettering | 99.9 % | 7 days | `sh.events.consumed` vs `sh.events.dead_lettered` | SH 4 tile |
| Agent requests completed without system error | 97 % | 7 days | `sh.agent.runs{status!=failed}` / all | SH 5 |
| Time to detect a simulated incident | <= 5 min | per drill | drill report | drill report |

Error budget policy (training): when a 30-day budget is more than 50 % spent, new feature work on that service pauses until reliability work brings it back.
