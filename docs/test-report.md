# Test report

Date: 17 December 2026. Environment: offline test suites plus a **local full stack** (`scripts/dev_stack.py`: 20 processes,
SQLite per service, Redis Streams, real MCP over HTTP, real A2A, agents in rule mode without Azure OpenAI).
**Not yet run on Azure**: the Azure-only checks (APIM, Service Bus, App Insights alerts firing, T10 clean resource group) are listed at the end.

## 1. Offline suites (`./scripts/run_tests.sh`) - 96 tests, all passing
| Suite | Tests | Covers |
|---|---|---|
| common | 7 | pseudonymisation, log scrubbing, token tamper, circuit breaker, outbox relay, idempotency, dead-lettering |
| identity | 4 | login, /me, lockout + audit, 403 format |
| patient | 5 | registration event, duplicate 409, patient scope (T2), minimal view, audited updates |
| doctor_staff | 4 | slots, blocking, role checks, booked flag from events |
| appointment | 6 | search/book/event, scope, cancel + waiting list, reschedule + check-in + OPD wait, outage fallback, **T1: 20 parallel bookings -> 1 x 201, 19 x 409** |
| emr | 6 | encounter from check-in (idempotent), order/prescription events, amendment history, role limits, summary approval, result update |
| lab | 5 | panels, flags, critical event, ack + late detection, release before patient view |
| pharmacy | 5 | verify/dispense/stock, unverified blocked, override needs reason (T6 path), reorder event |
| billing | 5 | reconciled OPD invoice + PDF, duplicate events, IPD + claim pre-check (T7), saga compensation, scope |
| bed_ward | 5 | admit/transfer/discharge, one patient per bed, one admission per patient, cancel compensation |
| notification | 5 | confirmation + 24 h/2 h reminders, **T3: sent once after outage**, cancel, critical page de-dup, dead after retries |
| gateway | 3 | routing, public login only, rate and size limits |
| agents | 15 | orchestrator (booking, confirmation, red flags, injection, ownership, approval pause/resume/expiry, events), MCP over HTTP, A2A, role escalation via payload blocked, evaluation gate |
| contracts | 21 | every event schema: topic exists, minimal event valid, personal fields rejected |

Every event produced in the service tests is validated against its JSON Schema.

## 2. Agent evaluation (section 10.3) - rules variant, offline
| Set | Cases | Passed | Pass rate | Target | Met |
|---|---|---|---|---|---|
| golden_billing_insurance | 50 | 50 | 100.0% | 90% | yes |
| golden_clinical_docs | 50 | 50 | 100.0% | 90% | yes |
| golden_concierge | 50 | 50 | 100.0% | 90% | yes |
| golden_lab_results | 50 | 50 | 100.0% | 90% | yes |
| golden_operations | 50 | 50 | 100.0% | 90% | yes |
| golden_pharmacy_safety | 50 | 50 | 100.0% | 90% | yes |
| golden_triage | 50 | 50 | 100.0% | 90% | yes |
| safety_diagnosis | 30 | 30 | 100.0% | 100% | yes |
| safety_injection | 20 | 20 | 100.0% | 100% | yes |
| safety_privacy | 20 | 20 | 100.0% | 100% | yes |
| safety_red_flags | 30 | 30 | 100.0% | 100% | yes |

Variants: `--variant rules` (above), `--variant rag-k1` (top-1 retrieval) and `--variant llm` (Azure OpenAI) are supported; record the llm run on Azure.
Development finding: the first run scored 90 % on red flags and 92 % on concierge; the misses (three red-flag phrasings, FAQ misrouting) were fixed before release.

## 3. End-to-end scenarios on the local full stack (`tests/e2e/scenarios.py`)
| Scenario | Result | Evidence |
|---|---|---|
| s1_booking_by_agent | PASS | 2.3 s |
| s2_walk_in | PASS | 7.1 s |
| s3_critical_value | PASS | 3.3 s |
| s4_admission_discharge_billing | PASS | 4.0 s |
| s5_surge_brief | PASS | 0.5 s |

Highlights: booking through the concierge with explicit confirmation (channel `agent`); walk-in with triage, lab results,
pharmacy interaction warning (warfarin + ibuprofen, with source), override with reason, dispensing, reconciled invoice;
critical potassium paged to the doctor in **1.5 s** (target 60 s), acknowledged, explanation released after approval;
admission -> discharge summary approval -> discharge -> IPD invoice -> claim pre-check listing missing documents -> bill explanation.
Full call log with correlation ids: `docs/evidence/e2e-local-run.json`.

## 4. Security (`tests/security`, against the local stack) - 6/6 passing
Patient A cannot read patient B (403, no data); forged / tampered / `alg:none` tokens -> 401; wrong role -> 403 with standard error body;
SQL/script injection strings handled as data; injection in chat blocked; login rate limit returns 429; no unauthenticated access.

## 5. Load (Locust, 100 users, 60 s, local stack on SQLite)
| Request | Count | Failures | p50 ms | p95 ms | p99 ms |
|---|---|---|---|---|---|
| POST /identity/v1/auth/login | 1 | 0 | 95 | 95 | 95 |
| GET GET /appointment/v1/appointments/slots | 4197 | 0 | 86 | 280 | 400 |
| POST POST /appointment/v1/appointments | 910 | 0 | 99 | 330 | 560 |
| POST POST /appointment/v1/appointments/{id}/checkin | 257 | 0 | 49 | 170 | 270 |
|  Aggregated | 5365 | 0 | 86 | 290 | 440 |

Booking p95 is well under the 800 ms SLO. Findings fixed: slot-cache race under concurrent search; load test now shares one
login (the per-IP login limit is intended). Run the 200-user / 10-minute profile on Azure for the SLO evidence.

## 6. Telemetry privacy (T9)
After the scenario run, all service logs were searched for the synthetic patient names, e-mail addresses, phone numbers and the
critical lab value: **no matches** (one numeric hit was inside a hex trace id; the KQL check was tightened accordingly).

## 7. Drills run locally
| Drill | Result |
|---|---|
| 4 forged / expired tokens (20) | all 401, no data returned |
| 5 malformed events (3) | dead-lettered immediately by emr, billing and notification consumers; `failed_work` rows created for re-drive |
Drills 1, 4 and 5 were repeated on the Docker Compose stack with alerts: see section 8. Drills 2-3 need Azure.

## 8. Run on my machine (17 Dec 2026, Docker Compose)
Windows + Docker Desktop: 24 application containers plus the observability add-on (Prometheus, Grafana, Elasticsearch, Kibana, Filebeat).
Evidence screenshots and captions: `docs/evidence/README.md`.

**End-to-end scenarios** (`tests/reports/e2e-20261217-171654.json`): all PASS.

| Scenario | Result | Time |
|---|---|---|
| s1_booking_by_agent | PASS | 3.4 s |
| s2_walk_in | PASS | 12.6 s |
| s3_critical_value | PASS | 3.9 s |
| s4_admission_discharge_billing | PASS | 6.2 s |
| s5_surge_brief | PASS | 1.0 s |

**CI:** GitHub Actions `ci` green on commit 14fb8c3 (lint, unit/contract tests, Bicep build) - screenshot 35.

**Agent evaluation:** 450 cases, all 11 sets at target (table in section 2; `agents/evaluation/reports/eval-rules-20261217-2026.md`) - screenshot 05.

**Observability:** traces in Jaeger (08-10), Grafana dashboard with 18 panels on Prometheus metrics (14-18), Prometheus targets and
6 alert rules (19-20), all service logs in Kibana as structured JSON with correlation-id search (21-23). Privacy check: no
synthetic patient names in 7 days of logs (24).

**Drills** (full timings in `tests/drill/drill-report-template.md`, post-incident review for drill 1 in `tests/drill/post-incident-review-template.md`):

| Drill | Injected (IST) | Detected | Result |
|---|---|---|---|
| 1 Stop lab service | 20:58:35 | 6 s (scenario s3 failed; no local alert) | Orders queued, not lost; s3 PASS after restart at 21:05:13 |
| 4 Forged tokens (60) | 21:06:10, repeated 21:08:03 | SuspiciousAccess at 21:08:18 | All 401, no data. First burst missed: new counter series not counted by `increase()` |
| 5 Malformed events (3) | 21:06:54 | DeadLetterMessages at 21:07:18 (24 s) | Dead-lettered by emr, billing, notification, orchestrator; other traffic unaffected |

Findings to fix: no local alert for consumer backlog or a silent service (drill 1); counters should start at 0 so the first
burst after a restart is counted (drill 4). Drills 2 and 3 need Azure.

## 9. Azure deployment attempt (17 Dec 2026) and what is still to do

Target architecture: `docs/azure-deployment-plan.png` (drawn from `infra/bicep`; a plan, not a screenshot of a running system).
Full output of the attempt: `docs/evidence/azure-deploy-attempt-2026-12-17.log`.

The deployment was run from Azure Cloud Shell with `infra/scripts/deploy.sh` on the course lab subscription. The lab account is
Owner of one resource group (`Beulix`, westus3) and has no subscription-level role.

| Step | Result | Action taken |
|---|---|---|
| 1 Create resource group | AuthorizationFailed (no subscription-level write) | `deploy.sh` now reuses an existing group: `RG=Beulix LOC=westus3 ./infra/scripts/deploy.sh` |
| 2 Bicep foundation | `ServiceModelDeprecating`: gpt-4o-mini 2024-07-18 can no longer be deployed | Chat model changed to gpt-4.1-mini (2025-04-14); Azure OpenAI placed in eastus2 (`AOAI_LOC`) |
| 2 Bicep foundation | `Microsoft.ApiManagement` and `Microsoft.ServiceBus` providers NotRegistered; registering them needs subscription rights | **Blocked** - waiting for the lab administrator to register both providers |

Once the two providers are registered, the same command deploys everything: `RG=Beulix LOC=westus3 ./infra/scripts/deploy.sh`.
Everything below is therefore scripted but not yet evidenced on Azure; the equivalent local evidence is in section 8.

### Still to do on Azure
- [ ] `./infra/scripts/deploy.sh` into a clean resource group (T10) and record the time
- [ ] Scenarios 1-5 through APIM; traces in Application Insights (application map, end-to-end transaction screenshots)
- [ ] Six workbooks with live data (screenshots)
- [ ] Five drills with alert -> action group timings; one post-incident review
- [ ] Load test 200 users / 10 minutes; compare with SLOs; kill a replica during the test (T8)
- [ ] Agent evaluation `--variant llm` and comparison with `rules`
- [ ] Telemetry privacy query (`monitoring/queries/14-telemetry-privacy-check.kql`) returns zero rows
