# notification-service

Templates, reminders and alerts via mock SMS and email.

Part of the Smart Hospital Platform (Milestone 3). Synthetic data only.

## Run locally
```bash
pip install -c ../../constraints.txt "../../common[redis]" -r requirements.txt
SERVICE_NAME=notification-service DATABASE_URL=sqlite:///./local.db BUS_BACKEND=memory uvicorn app.main:app --reload --port 8000
pytest -q tests                       # unit + contract tests
```
In the full stack use `docker compose up` (repository root) or `python scripts/dev_stack.py`.

## Data owned (database per service)
`audit_log`, `failed_work`, `notifications`, `outbox`, `processed_events`, `templates`

`outbox`, `processed_events`, `failed_work` and `audit_log` come from the shared service template.

## Events
- **Publishes** (via the transactional outbox): none
- **Consumes** (idempotent; subscription `notification-service`): `AppointmentBooked`, `AppointmentCancelled`, `AppointmentRescheduled`, `CriticalLabValueDetected`, `InvoiceGenerated`, `LabResultReady`, `PatientAdmitted`, `PatientDischarged`, `PatientRegistered`, `PaymentReceived`, `StockBelowReorderLevel`, `WaitlistSlotOffered` from appointment-events, bed-events, billing-events, lab-events, patient-events, pharmacy-events
- **Background jobs:** notification-dispatch

Schemas: `events/schemas/`. Catalogue: `events/catalogue.md`.

## API (versioned `/v1`; full contract in `openapi.json`)
| Method | Path | Summary |
|---|---|---|
| `GET` | `/health` | Health |
| `GET` | `/ready` | Ready |
| `POST` | `/v1/notifications` | Create |
| `GET` | `/v1/notifications` | List  |
| `GET` | `/v1/notifications/{nid}` | Get |
| `POST` | `/v1/notifications/dispatch` | Dispatch |
| `GET` | `/v1/admin/failed-work` | List Failed |
| `POST` | `/v1/admin/failed-work/{item_id}/redrive` | Redrive |
| `GET` | `/v1/admin/outbox` | Outbox Backlog |

Every route validates the JWT and enforces the role matrix (section 6.2) and patient scope inside the service. Errors use
`{"error": {"code", "message", "correlation_id"}}` (see `monitoring/error_catalogue.md`).

## Operations
- Probes: `GET /health` (liveness), `GET /ready` (database + message bus)
- Telemetry: OpenTelemetry traces/metrics, JSON logs with `correlation_id` and `patient_ref` (never names)
- Migrations: `alembic upgrade head` (run by the pipeline as a Container Apps job)
- Image: `docker build -f services/notification/Dockerfile .` (from the repository root)
