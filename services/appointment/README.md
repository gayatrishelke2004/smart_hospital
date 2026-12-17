# appointment-service

Booking, rescheduling, cancellation, check-in, waiting list.

Part of the Smart Hospital Platform (Milestone 3). Synthetic data only.

## Run locally
```bash
pip install -c ../../constraints.txt "../../common[redis]" -r requirements.txt
SERVICE_NAME=appointment-service DATABASE_URL=sqlite:///./local.db BUS_BACKEND=memory uvicorn app.main:app --reload --port 8000
pytest -q tests                       # unit + contract tests
```
In the full stack use `docker compose up` (repository root) or `python scripts/dev_stack.py`.

## Data owned (database per service)
`appointments`, `audit_log`, `failed_work`, `outbox`, `processed_events`, `slot_cache`, `slot_locks`, `waitlist`

`outbox`, `processed_events`, `failed_work` and `audit_log` come from the shared service template.

## Events
- **Publishes** (via the transactional outbox): `AppointmentBooked`, `AppointmentCancelled`, `AppointmentNoShow`, `AppointmentRescheduled`, `PatientCheckedIn`, `WaitlistSlotOffered`
- **Consumes** (idempotent; subscription `appointment-service`): none 
- **Background jobs:** outbox relay only

Schemas: `events/schemas/`. Catalogue: `events/catalogue.md`.

## API (versioned `/v1`; full contract in `openapi.json`)
| Method | Path | Summary |
|---|---|---|
| `GET` | `/health` | Health |
| `GET` | `/ready` | Ready |
| `GET` | `/v1/appointments/slots` | Search Slots |
| `POST` | `/v1/appointments` | Book |
| `GET` | `/v1/appointments` | List Appts |
| `GET` | `/v1/appointments/{appointment_id}` | Get One |
| `PUT` | `/v1/appointments/{appointment_id}` | Reschedule |
| `POST` | `/v1/appointments/{appointment_id}/cancel` | Cancel |
| `POST` | `/v1/appointments/{appointment_id}/checkin` | Checkin |
| `POST` | `/v1/appointments/{appointment_id}/start` | Start Consultation |
| `POST` | `/v1/appointments/{appointment_id}/complete` | Complete |
| `POST` | `/v1/appointments/{appointment_id}/noshow` | Noshow |
| `POST` | `/v1/waitlist` | Join Waitlist |
| `GET` | `/v1/waitlist` | Waitlist |
| `GET` | `/v1/appointments-stats` | Stats |
| `GET` | `/v1/admin/failed-work` | List Failed |
| `POST` | `/v1/admin/failed-work/{item_id}/redrive` | Redrive |
| `GET` | `/v1/admin/outbox` | Outbox Backlog |

Every route validates the JWT and enforces the role matrix (section 6.2) and patient scope inside the service. Errors use
`{"error": {"code", "message", "correlation_id"}}` (see `monitoring/error_catalogue.md`).

## Operations
- Probes: `GET /health` (liveness), `GET /ready` (database + message bus)
- Telemetry: OpenTelemetry traces/metrics, JSON logs with `correlation_id` and `patient_ref` (never names)
- Migrations: `alembic upgrade head` (run by the pipeline as a Container Apps job)
- Image: `docker build -f services/appointment/Dockerfile .` (from the repository root)
