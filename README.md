# Smart Hospital Platform — Milestone 3

Microservices, AI agents, monitoring and observability on Microsoft Azure for **CityCare Multi-Specialty Hospital (fictional)**.
Built against *Smart Hospital Milestone 3 — End-to-End Case Study* (Beulix Solutions, v1.0).

> **Training exercise.** The agents give decision support only and must never be used for real clinical decisions.
> Use synthetic data only. Never load real patient information into any environment built from this repository.

## What is in the box

| Area | What you get | Where |
|---|---|---|
| Microservices | 10 FastAPI services (identity + 9 business), database per service, `/v1` APIs, OpenAPI, Alembic migrations | `services/` |
| Service template | Logging, telemetry, auth, errors, outbox, idempotent consumers, resilience, health probes, `create_service.py` | `common/`, `templates/service/`, `scripts/create_service.py` |
| Events | 21 events, envelope with `correlation_id` + `traceparent`, outbox, dead-lettering, saga with compensation, JSON-Schema contracts | `events/`, `common/shcommon/{outbox,consumer,bus}.py` |
| Gateway | Azure API Management policies + a local gateway that mirrors them (JWT, rate limits, size limits, correlation id) | `infra/apim/`, `gateway/` |
| AI agents | Orchestrator (LangGraph) + 7 agents over A2A, 7 MCP servers, RAG (Azure AI Search / local BM25), guardrails, human approvals, memory, Foundry-hosted variant | `agents/` |
| Agent evaluation | 450 cases: 7 golden sets x 50 + safety sets (diagnosis 30, red flags 30, privacy 20, injection 20) | `agents/evaluation/` |
| Monitoring | 20 KQL queries, 6 workbooks, 14 alert rules, SLOs, runbook, error catalogue, 5 drill scripts | `monitoring/`, `infra/monitoring/`, `tests/drill/` |
| Azure | Bicep (foundation + Container Apps + workbooks), deployment / migration / rollout / teardown scripts | `infra/` |
| CI/CD | GitHub Actions: lint, tests, eval gate, Bicep build, image scan, migrations, revision rollout with rollback, smoke | `.github/workflows/` |
| Tests | 96 offline tests, e2e scenarios 1–5, security, load (Locust/k6), contract | `*/tests/`, `tests/` |

Documentation: [architecture](docs/architecture.md) · [design note](docs/design-note.md) · [backlog and Definition of Done](docs/backlog.md) · [test report](docs/test-report.md) · [runbook](monitoring/runbook.md) · [event catalogue](events/catalogue.md).

## Quick start (local, Docker)

```bash
cp .env.example .env            # set PG_PASSWORD, JWT_SECRET, PATIENT_REF_HMAC_KEY
docker compose up --build       # 24 containers: services, agents, MCP, orchestrator, gateway, Postgres, Redis, OTel, Jaeger
python tests/e2e/scenarios.py --gateway http://localhost:8080
```
- Gateway: http://localhost:8080 (e.g. `POST /identity/v1/auth/login`, then `/appointment/v1/...`, `/chat/v1/chat`)
- Traces: Jaeger at http://localhost:16686
- Seeded synthetic users (password `Synthetic#2026`): `patient1`, `patient2`, `reception1`, `doctor1`, `doctor2`, `nurse1`, `labtech1`, `pharma1`, `billing1`, `admin1`, `sre1`

**Prometheus, Grafana and ELK (optional):** `docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d` adds Grafana (http://localhost:3000), Prometheus (http://localhost:9090) and Kibana (http://localhost:5601). See [docs/observability-local.md](docs/observability-local.md).

Without Docker (Linux, macOS or WSL with a local Redis): `python scripts/dev_stack.py` starts the same 20 processes on SQLite.

Without Azure OpenAI the agents run their deterministic rule paths (booking parser, triage rules, templates). Set `AOAI_ENDPOINT` and `SEARCH_ENDPOINT` to use the model and Azure AI Search.

## Run the tests

```bash
pip install -c constraints.txt "./common[redis]" -r agents/requirements.txt pytest jsonschema bcrypt email-validator
./scripts/run_tests.sh                                   # all offline suites (services, gateway, agents + eval gate, contracts)
python -m agents.evaluation.run_eval                     # agent evaluation report -> agents/evaluation/reports/
GATEWAY_URL=http://localhost:8080 pytest tests/security  # against a running stack
locust -f tests/load/locustfile.py --host http://localhost:8080 --headless -u 200 -r 20 -t 10m
```

## Deploy to Azure

```bash
az login
./infra/scripts/deploy.sh          # resource group, Bicep foundation, Key Vault secrets, images, migrations, apps, APIM, monitoring
python data/generate_synthetic.py --gateway <APIM gateway URL>
python -m agents.rag.ingest        # build the AI Search index (needs Search Index Data Contributor for you)
./infra/scripts/teardown.sh        # after the demo
```
Defaults: resource group `rg-smarthospital-dev`, region `centralindia` (override `RG`, `LOC`, `PREFIX`). Only the gateway backend has external ingress (restricted to APIM's IPs); every service and agent is internal.

## Repository layout (Appendix A)

```
common/            shared package (shcommon): config, logging, telemetry, auth, errors, outbox, bus, consumer, audit, resilience
services/          identity patient doctor_staff appointment emr lab pharmacy billing bed_ward notification
                   (each: app/ tests/ migrations/ Dockerfile README.md openapi.json requirements.txt)
gateway/           local stand-in for API Management
agents/            orchestrator concierge triage clinical_docs lab_results pharmacy_safety billing_insurance operations
                   guardrails mcp_servers rag evaluation core tests
events/            event schemas, catalogue, generator
infra/             bicep/ scripts/ apim/ monitoring/ (workbooks, alert deployment) local/ (compose config)
monitoring/        queries/ runbook.md error_catalogue.md slo.md alerts/
data/              knowledge/ (synthetic RAG sources) generate_synthetic.py
tests/             e2e/ load/ security/ contract/ drill/
templates/service/ service template used by scripts/create_service.py
docs/              architecture, design note, backlog, test report, evidence
```

## Notes and known limits
- JWTs are HS256 signed by the identity service (stretch goal: Entra ID). The key lives in Key Vault and APIM named values.
- `infra/bicep/*.bicep` was written for current API versions but not compiled in this environment; CI runs `az bicep build`.
- Foundry Agent Service and Azure SDK calls (`agents/billing_insurance/foundry.py`, `agents/rag/ingest.py`) follow current SDKs; check method names against the versions you install (Appendix D).
- Pinned versions in `constraints.txt` are the ones the tests ran with; Azure SDKs are pinned by minimum version.
