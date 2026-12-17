# bed-ward-service

Wards, beds, admission, transfer, discharge and occupancy.

Part of the Smart Hospital Platform (Milestone 3). Synthetic data only.

## Run locally
```bash
pip install -c ../../constraints.txt "../../common[redis]" -r requirements.txt
SERVICE_NAME=bed-ward-service DATABASE_URL=sqlite:///./local.db BUS_BACKEND=memory uvicorn app.main:app --reload --port 8000
pytest -q tests                       # unit + contract tests
```
In the full stack use `docker compose up` (repository root) or `python scripts/dev_stack.py`.

## Data owned (database per service)
`admissions`, `audit_log`, `beds`, `failed_work`, `outbox`, `processed_events`, `transfers`, `wards`

`outbox`, `processed_events`, `failed_work` and `audit_log` come from the shared service template.

## Events
- **Publishes** (via the transactional outbox): `AdmissionCancelled`, `PatientAdmitted`, `PatientDischarged`, `PatientTransferred`
- **Consumes** (idempotent; subscription `bed-ward-service`): none 
- **Background jobs:** outbox relay only

Schemas: `events/schemas/`. Catalogue: `events/catalogue.md`.

## API (versioned `/v1`; full contract in `openapi.json`)
| Method | Path | Summary |
|---|---|---|
| `GET` | `/health` | Health |
| `GET` | `/ready` | Ready |
| `GET` | `/v1/wards` | Wards |
| `GET` | `/v1/beds` | Beds |
| `PUT` | `/v1/beds/{bed_id}` | Set Bed |
| `POST` | `/v1/admissions` | Admit |
| `GET` | `/v1/admissions/{aid}` | Get Admission |
| `POST` | `/v1/admissions/{aid}/transfer` | Transfer |
| `POST` | `/v1/admissions/{aid}/discharge` | Discharge |
| `POST` | `/v1/admissions/{aid}/cancel` | Cancel |
| `GET` | `/v1/occupancy` | Occ |
| `GET` | `/v1/admin/failed-work` | List Failed |
| `POST` | `/v1/admin/failed-work/{item_id}/redrive` | Redrive |
| `GET` | `/v1/admin/outbox` | Outbox Backlog |

Every route validates the JWT and enforces the role matrix (section 6.2) and patient scope inside the service. Errors use
`{"error": {"code", "message", "correlation_id"}}` (see `monitoring/error_catalogue.md`).

## Operations
- Probes: `GET /health` (liveness), `GET /ready` (database + message bus)
- Telemetry: OpenTelemetry traces/metrics, JSON logs with `correlation_id` and `patient_ref` (never names)
- Migrations: `alembic upgrade head` (run by the pipeline as a Container Apps job)
- Image: `docker build -f services/bed_ward/Dockerfile .` (from the repository root)
