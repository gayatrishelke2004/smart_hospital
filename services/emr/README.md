# emr-service

Clinical records: encounters, vitals, notes, allergies, orders, prescriptions.

Part of the Smart Hospital Platform (Milestone 3). Synthetic data only.

## Run locally
```bash
pip install -c ../../constraints.txt "../../common[redis]" -r requirements.txt
SERVICE_NAME=emr-service DATABASE_URL=sqlite:///./local.db BUS_BACKEND=memory uvicorn app.main:app --reload --port 8000
pytest -q tests                       # unit + contract tests
```
In the full stack use `docker compose up` (repository root) or `python scripts/dev_stack.py`.

## Data owned (database per service)
`allergies`, `audit_log`, `charts`, `diagnoses`, `encounters`, `failed_work`, `lab_orders`, `note_versions`, `notes`, `outbox`, `prescriptions`, `processed_events`, `summaries`, `vitals`

`outbox`, `processed_events`, `failed_work` and `audit_log` come from the shared service template.

## Events
- **Publishes** (via the transactional outbox): `EncounterClosed`, `LabOrdered`, `PrescriptionIssued`
- **Consumes** (idempotent; subscription `emr-service`): `LabResultReady`, `MedicationDispensed`, `PatientAdmitted`, `PatientCheckedIn`, `PatientDischarged`, `PatientRegistered` from appointment-events, bed-events, lab-events, patient-events, pharmacy-events
- **Background jobs:** outbox relay only

Schemas: `events/schemas/`. Catalogue: `events/catalogue.md`.

## API (versioned `/v1`; full contract in `openapi.json`)
| Method | Path | Summary |
|---|---|---|
| `GET` | `/health` | Health |
| `GET` | `/ready` | Ready |
| `POST` | `/v1/encounters` | Open Encounter |
| `GET` | `/v1/encounters` | List Encounters |
| `GET` | `/v1/encounters/{eid}` | Get Encounter |
| `POST` | `/v1/encounters/{eid}/vitals` | Add Vitals |
| `GET` | `/v1/patients/{pid}/vitals/latest` | Latest Vitals |
| `POST` | `/v1/encounters/{eid}/notes` | Add Note |
| `PUT` | `/v1/notes/{note_id}` | Amend Note |
| `GET` | `/v1/notes/{note_id}/history` | Note History |
| `POST` | `/v1/encounters/{eid}/diagnoses` | Add Dx |
| `POST` | `/v1/patients/{pid}/allergies` | Add Allergy |
| `GET` | `/v1/patients/{pid}/allergies` | Allergies |
| `POST` | `/v1/encounters/{eid}/orders` | Order Tests |
| `POST` | `/v1/prescriptions` | Prescribe |
| `GET` | `/v1/prescriptions/{rx_id}` | Get Rx |
| `POST` | `/v1/encounters/{eid}/close` | Close |
| `POST` | `/v1/encounters/{eid}/summaries` | Save Draft |
| `GET` | `/v1/summaries/{sid}` | Get Summary |
| `POST` | `/v1/summaries/{sid}/decision` | Decide Summary |
| `GET` | `/v1/patients/{pid}/summaries` | Patient Summaries |
| `GET` | `/v1/admin/failed-work` | List Failed |
| `POST` | `/v1/admin/failed-work/{item_id}/redrive` | Redrive |
| `GET` | `/v1/admin/outbox` | Outbox Backlog |

Every route validates the JWT and enforces the role matrix (section 6.2) and patient scope inside the service. Errors use
`{"error": {"code", "message", "correlation_id"}}` (see `monitoring/error_catalogue.md`).

## Operations
- Probes: `GET /health` (liveness), `GET /ready` (database + message bus)
- Telemetry: OpenTelemetry traces/metrics, JSON logs with `correlation_id` and `patient_ref` (never names)
- Migrations: `alembic upgrade head` (run by the pipeline as a Container Apps job)
- Image: `docker build -f services/emr/Dockerfile .` (from the repository root)
