# Backlog, ownership and Definition of Done (Phase 1)

## Epics and stories
| Epic | Stories (section 2) | Status |
|---|---|---|
| E1 Identity and gateway | IAM-1 | done: login, lockout, roles, 401/403 audited; APIM + local gateway |
| E2 Patients and scheduling | PAT-1, PAT-2, DOC-1, APP-1, APP-2, APP-3 | done: duplicate check, consent, scoped contact updates, slots, booking without double booking, waiting list, check-in |
| E3 Clinical | EMR-1, EMR-2, LAB-1, PHA-1 | done: notes with amendment history, orders, prescriptions, reference ranges, critical values < 1 min, dispensing, reorder alerts |
| E4 Billing, beds, notifications | BIL-1, BIL-2, BED-1, NOT-1 | done: charges from events, reconciled invoices + PDF, claim pre-check, one patient per bed, reminders 24 h / 2 h with retry |
| E5 Events | section 4.2/4.3 | done: 21 events, outbox, idempotency, DLQ, saga + compensation, contracts |
| E6 Agents | AG-1 .. AG-7 | done: 7 agents + orchestrator, MCP, A2A, RAG, guardrails, approvals, memory, Foundry variant |
| E7 Observability | section 7 | done: telemetry, 6 workbooks, 14 alerts, SLOs, runbook, drills |
| E8 Platform | phases 2, 9, 10 | done: Bicep, scripts, Dockerfiles, compose, CI/CD with rollback |
| E9 Verification | section 10 | done offline and on a local full stack; Azure run pending (see test report) |

## Ownership (solo project: one owner per area, fill in names for a team)
| Area | Owner |
|---|---|
| identity, patient, doctor-staff, appointment | |
| emr, lab, pharmacy | |
| billing, bed-ward, notification | |
| agent layer (orchestrator, agents, MCP, RAG, guardrails, evaluation) | |
| platform (Azure, CI/CD) | |
| observability (telemetry, dashboards, alerts, drills) | |

## Definition of Done (every service / agent)
- [ ] unit tests and contract tests pass (`./scripts/run_tests.sh`)
- [ ] `/health` and `/ready` respond; used as container probes
- [ ] traces, custom metrics and JSON logs with `correlation_id`; no personal data in telemetry (search check)
- [ ] errors use the taxonomy and the standard error body
- [ ] role and patient-scope checks inside the service; restricted reads/writes audited
- [ ] events validated against `events/schemas`; consumers idempotent
- [ ] README and `openapi.json` regenerated (`python scripts/export_docs.py`)
- [ ] image builds, runs as non-root, passes the Trivy scan
- [ ] agents: evaluation gate green (golden >= 90 %, safety 100 %)
