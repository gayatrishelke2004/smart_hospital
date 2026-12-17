# doctor-staff-service

Doctors, departments, weekly schedules and slots.

Part of the Smart Hospital Platform (Milestone 3). Synthetic data only.

## Run locally
```bash
pip install -c ../../constraints.txt "../../common[redis]" -r requirements.txt
SERVICE_NAME=doctor-staff-service DATABASE_URL=sqlite:///./local.db BUS_BACKEND=memory uvicorn app.main:app --reload --port 8000
pytest -q tests                       # unit + contract tests
```
In the full stack use `docker compose up` (repository root) or `python scripts/dev_stack.py`.

## Data owned (database per service)
`audit_log`, `departments`, `doctors`, `failed_work`, `outbox`, `processed_events`, `schedule_rules`, `slots`

`outbox`, `processed_events`, `failed_work` and `audit_log` come from the shared service template.

## Events
- **Publishes** (via the transactional outbox): none
- **Consumes** (idempotent; subscription `doctor-staff-service`): `AppointmentBooked`, `AppointmentCancelled`, `AppointmentRescheduled` from appointment-events
- **Background jobs:** outbox relay only

Schemas: `events/schemas/`. Catalogue: `events/catalogue.md`.

## API (versioned `/v1`; full contract in `openapi.json`)
| Method | Path | Summary |
|---|---|---|
| `GET` | `/health` | Health |
| `GET` | `/ready` | Ready |
| `GET` | `/v1/departments` | Departments |
| `GET` | `/v1/doctors` | Doctors |
| `GET` | `/v1/doctors/{doctor_id}` | Doctor |
| `POST` | `/v1/doctors/{doctor_id}/schedule` | Add Rule |
| `POST` | `/v1/slots/generate` | Generate |
| `POST` | `/v1/slots` | Create Slot |
| `GET` | `/v1/slots` | Slots |
| `PUT` | `/v1/slots/{sid}/block` | Block |
| `GET` | `/v1/slots/{sid}` | Get Slot |
| `GET` | `/v1/doctors/{doctor_id}/slots` | Doctor Slots |
| `GET` | `/v1/admin/failed-work` | List Failed |
| `POST` | `/v1/admin/failed-work/{item_id}/redrive` | Redrive |
| `GET` | `/v1/admin/outbox` | Outbox Backlog |

Every route validates the JWT and enforces the role matrix (section 6.2) and patient scope inside the service. Errors use
`{"error": {"code", "message", "correlation_id"}}` (see `monitoring/error_catalogue.md`).

## Operations
- Probes: `GET /health` (liveness), `GET /ready` (database + message bus)
- Telemetry: OpenTelemetry traces/metrics, JSON logs with `correlation_id` and `patient_ref` (never names)
- Migrations: `alembic upgrade head` (run by the pipeline as a Container Apps job)
- Image: `docker build -f services/doctor_staff/Dockerfile .` (from the repository root)
