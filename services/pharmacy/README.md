# pharmacy-service

Prescription verification, dispensing and stock.

Part of the Smart Hospital Platform (Milestone 3). Synthetic data only.

## Run locally
```bash
pip install -c ../../constraints.txt "../../common[redis]" -r requirements.txt
SERVICE_NAME=pharmacy-service DATABASE_URL=sqlite:///./local.db BUS_BACKEND=memory uvicorn app.main:app --reload --port 8000
pytest -q tests                       # unit + contract tests
```
In the full stack use `docker compose up` (repository root) or `python scripts/dev_stack.py`.

## Data owned (database per service)
`audit_log`, `dispenses`, `drugs`, `failed_work`, `outbox`, `processed_events`, `stock_movements`, `verification_queue`

`outbox`, `processed_events`, `failed_work` and `audit_log` come from the shared service template.

## Events
- **Publishes** (via the transactional outbox): `MedicationDispensed`, `StockBelowReorderLevel`
- **Consumes** (idempotent; subscription `pharmacy-service`): `PrescriptionIssued` from emr-events
- **Background jobs:** outbox relay only

Schemas: `events/schemas/`. Catalogue: `events/catalogue.md`.

## API (versioned `/v1`; full contract in `openapi.json`)
| Method | Path | Summary |
|---|---|---|
| `GET` | `/health` | Health |
| `GET` | `/ready` | Ready |
| `GET` | `/v1/pharmacy/queue` | Queue |
| `GET` | `/v1/pharmacy/queue/{rx}` | Queue Item |
| `POST` | `/v1/pharmacy/queue/{rx}/warnings` | Attach Warnings |
| `POST` | `/v1/pharmacy/queue/{rx}/verify` | Verify |
| `POST` | `/v1/pharmacy/dispense` | Dispense |
| `GET` | `/v1/pharmacy/stock` | Stock |
| `GET` | `/v1/pharmacy/drugs/{code}` | Drug |
| `POST` | `/v1/pharmacy/stock/{code}/receive` | Receive |
| `GET` | `/v1/admin/failed-work` | List Failed |
| `POST` | `/v1/admin/failed-work/{item_id}/redrive` | Redrive |
| `GET` | `/v1/admin/outbox` | Outbox Backlog |

Every route validates the JWT and enforces the role matrix (section 6.2) and patient scope inside the service. Errors use
`{"error": {"code", "message", "correlation_id"}}` (see `monitoring/error_catalogue.md`).

## Operations
- Probes: `GET /health` (liveness), `GET /ready` (database + message bus)
- Telemetry: OpenTelemetry traces/metrics, JSON logs with `correlation_id` and `patient_ref` (never names)
- Migrations: `alembic upgrade head` (run by the pipeline as a Container Apps job)
- Image: `docker build -f services/pharmacy/Dockerfile .` (from the repository root)
