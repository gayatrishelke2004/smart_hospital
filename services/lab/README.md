# lab-service

Lab orders, results, reference ranges and critical values.

Part of the Smart Hospital Platform (Milestone 3). Synthetic data only.

## Run locally
```bash
pip install -c ../../constraints.txt "../../common[redis]" -r requirements.txt
SERVICE_NAME=lab-service DATABASE_URL=sqlite:///./local.db BUS_BACKEND=memory uvicorn app.main:app --reload --port 8000
pytest -q tests                       # unit + contract tests
```
In the full stack use `docker compose up` (repository root) or `python scripts/dev_stack.py`.

## Data owned (database per service)
`audit_log`, `critical_alerts`, `explanations`, `failed_work`, `lab_orders`, `lab_results`, `outbox`, `processed_events`, `reference_ranges`

`outbox`, `processed_events`, `failed_work` and `audit_log` come from the shared service template.

## Events
- **Publishes** (via the transactional outbox): `CriticalLabValueAcknowledged`, `CriticalLabValueDetected`, `LabResultReady`
- **Consumes** (idempotent; subscription `lab-service`): `LabOrdered` from emr-events
- **Background jobs:** critical-late-check

Schemas: `events/schemas/`. Catalogue: `events/catalogue.md`.

## API (versioned `/v1`; full contract in `openapi.json`)
| Method | Path | Summary |
|---|---|---|
| `GET` | `/health` | Health |
| `GET` | `/ready` | Ready |
| `GET` | `/v1/lab/orders` | Orders |
| `GET` | `/v1/lab/orders/{oid}` | Get Order |
| `POST` | `/v1/lab/orders/{oid}/collect` | Collect |
| `POST` | `/v1/lab/orders/{oid}/results` | Enter Results |
| `GET` | `/v1/lab/reference-ranges/{code}` | Reference |
| `GET` | `/v1/lab/critical` | Critical |
| `POST` | `/v1/lab/critical/{alert_id}/sent` | Mark Sent |
| `POST` | `/v1/lab/critical/{alert_id}/ack` | Acknowledge |
| `POST` | `/v1/lab/orders/{oid}/explanations` | Draft Explanation |
| `POST` | `/v1/lab/explanations/{eid}/decision` | Decide |
| `GET` | `/v1/lab/patients/{pid}/released` | Released |
| `GET` | `/v1/admin/failed-work` | List Failed |
| `POST` | `/v1/admin/failed-work/{item_id}/redrive` | Redrive |
| `GET` | `/v1/admin/outbox` | Outbox Backlog |

Every route validates the JWT and enforces the role matrix (section 6.2) and patient scope inside the service. Errors use
`{"error": {"code", "message", "correlation_id"}}` (see `monitoring/error_catalogue.md`).

## Operations
- Probes: `GET /health` (liveness), `GET /ready` (database + message bus)
- Telemetry: OpenTelemetry traces/metrics, JSON logs with `correlation_id` and `patient_ref` (never names)
- Migrations: `alembic upgrade head` (run by the pipeline as a Container Apps job)
- Image: `docker build -f services/lab/Dockerfile .` (from the repository root)
