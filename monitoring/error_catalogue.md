# Error catalogue (section 7.9)

Every error response has the shape `{"error": {"code", "message", "correlation_id"}}`. The code is also set on the active span (`error.code`) and in the log line (`error_code`), so the Application Insights *Failures* view groups by it. Implemented in `common/shcommon/errors.py`.

| Code | HTTP | Example cause | Retry? | Alert? | Raised by |
|---|---|---|---|---|---|
| `VALIDATION_ERROR` | 422 | Invalid input; unknown test code; payment above balance | No | No | all services |
| `NOT_FOUND` | 404 | Unknown id | No | No | all services |
| `DB_CONFLICT` | 409 | Concurrent booking of the same slot; bed already taken | No (return 409) | If sustained | appointment, bed-ward |
| `DB_ERROR` | 503 | Database connection failure | Yes, backoff | If sustained | all services |
| `DEP_TIMEOUT` | 504 | Downstream service slow | Yes, backoff + circuit breaker | If sustained | resilience.ServiceClient |
| `DEP_UNAVAILABLE` | 503 | Downstream down or circuit open | Yes, backoff + circuit breaker | If sustained | resilience.ServiceClient |
| `EVENT_PUBLISH_FAILED` | - | Service Bus unavailable; outbox row stays pending | Yes (relay retries) | Yes | outbox relay |
| `EVENT_DEAD_LETTER` | - | Poison message / max delivery count | Replay after fix | Yes | consumers |
| `AUTH_INVALID` | 401 | Missing, expired or forged token | No | On spike (security) | gateway, every service |
| `AUTH_FORBIDDEN` | 403 | Role lacks permission; patient-scope violation | No | On spike (security) | every service |
| `RATE_LIMITED` | 429 | Gateway rate limit | After `retry-after` | No | gateway / APIM |
| `LLM_RATE_LIMIT` | 503 | Azure OpenAI 429 | Yes, backoff; then rule fallback | If sustained | agents |
| `LLM_TIMEOUT` | 504 | Azure OpenAI slow | Yes, backoff | If sustained | agents |
| `GUARDRAIL_BLOCKED` | 422 | Safety rule stopped an output or action | No | On spike | guardrails |
| `APPROVAL_EXPIRED` | 410 | Human did not approve in time | Escalate | If sustained | orchestrator |
| `CONFIG_ERROR` | 500 | Missing configuration or secret | No | Yes (critical) | startup |
| `NOTIFICATION_FAILED` | - | Mock provider kept failing; notification dead | Re-drive | Yes (failed_work) | notification |
| `CRITICAL_ACK_LATE` | - | Critical value not acknowledged in time | - | Sev 1 | lab |
| `INTERNAL_ERROR` | 500 | Unhandled exception (bug) | No | Via failure rate | all |

Failed work that needs follow-up (dead-lettered events, dead notifications, expired approvals) is stored in each service's `failed_work` table and re-driven with `POST /v1/admin/failed-work/{id}/redrive`.
