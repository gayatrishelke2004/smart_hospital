# billing-service

Charges, invoices, payments and claim pre-check (mock insurer).

Part of the Smart Hospital Platform (Milestone 3). Synthetic data only.

## Run locally
```bash
pip install -c ../../constraints.txt "../../common[redis]" -r requirements.txt
SERVICE_NAME=billing-service DATABASE_URL=sqlite:///./local.db BUS_BACKEND=memory uvicorn app.main:app --reload --port 8000
pytest -q tests                       # unit + contract tests
```
In the full stack use `docker compose up` (repository root) or `python scripts/dev_stack.py`.

## Data owned (database per service)
`audit_log`, `charges`, `claims`, `failed_work`, `invoices`, `outbox`, `payments`, `processed_events`, `stays`, `tariffs`

`outbox`, `processed_events`, `failed_work` and `audit_log` come from the shared service template.

## Events
- **Publishes** (via the transactional outbox): `InvoiceGenerated`, `PaymentReceived`
- **Consumes** (idempotent; subscription `billing-service`): `AdmissionCancelled`, `EncounterClosed`, `LabResultReady`, `MedicationDispensed`, `PatientAdmitted`, `PatientDischarged`, `PatientRegistered` from bed-events, emr-events, lab-events, patient-events, pharmacy-events
- **Background jobs:** outbox relay only

Schemas: `events/schemas/`. Catalogue: `events/catalogue.md`.

## API (versioned `/v1`; full contract in `openapi.json`)
| Method | Path | Summary |
|---|---|---|
| `GET` | `/health` | Health |
| `GET` | `/ready` | Ready |
| `GET` | `/v1/charges` | Charges |
| `POST` | `/v1/invoices` | Create Invoice |
| `GET` | `/v1/invoices` | List Invoices |
| `GET` | `/v1/invoices/{iid}` | Get Invoice |
| `GET` | `/v1/invoices/{iid}/pdf` | Invoice Pdf |
| `POST` | `/v1/invoices/{iid}/payments` | Pay |
| `POST` | `/v1/claims/precheck` | Precheck |
| `POST` | `/v1/claims/{cid}/submit` | Submit |
| `POST` | `/v1/mock-insurer/claims` | Mock Insurer |
| `GET` | `/v1/billing-summary` | Summary |
| `GET` | `/v1/admin/failed-work` | List Failed |
| `POST` | `/v1/admin/failed-work/{item_id}/redrive` | Redrive |
| `GET` | `/v1/admin/outbox` | Outbox Backlog |

Every route validates the JWT and enforces the role matrix (section 6.2) and patient scope inside the service. Errors use
`{"error": {"code", "message", "correlation_id"}}` (see `monitoring/error_catalogue.md`).

## Operations
- Probes: `GET /health` (liveness), `GET /ready` (database + message bus)
- Telemetry: OpenTelemetry traces/metrics, JSON logs with `correlation_id` and `patient_ref` (never names)
- Migrations: `alembic upgrade head` (run by the pipeline as a Container Apps job)
- Image: `docker build -f services/billing/Dockerfile .` (from the repository root)
