#!/usr/bin/env python3
"""Generate services/<svc>/openapi.json and services/<svc>/README.md from the code.

    python scripts/export_docs.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROBE = r'''
import json, os, sys
os.environ["SH_SKIP_MODULE_APP"] = "1"
from app.main import create_app
from shcommon.bus import InMemoryBus
app = create_app("sqlite://", InMemoryBus(), start_workers=False)
rt = app.state.runtime
print(json.dumps({"openapi": app.openapi(), "consumes": sorted(rt.consumer.handlers), "topics": sorted(rt.consumer.topics),
                  "loops": [n for n, _f, _i in rt.loops], "tables": sorted(rt.db.base.metadata.tables)}))
'''
PRODUCES = {}
for schema in (ROOT / "events" / "schemas").glob("*.json"):
    doc = json.loads(schema.read_text())
    producer = doc["description"].split(".")[0].replace("Producer: ", "").strip()
    PRODUCES.setdefault(producer.replace("-", "_"), []).append(schema.stem)


def main() -> None:
    env = {**os.environ, "PYTHONPATH": f"{ROOT}{os.pathsep}{ROOT / 'common'}"}
    for svc_dir in sorted((ROOT / "services").iterdir()):
        if not (svc_dir / "app" / "main.py").exists():
            continue
        out = subprocess.run([sys.executable, "-c", PROBE], cwd=svc_dir, env=env, capture_output=True, text=True, check=True)
        info = json.loads(out.stdout.strip().splitlines()[-1])
        spec = info["openapi"]
        (svc_dir / "openapi.json").write_text(json.dumps(spec, indent=2))
        name = spec["info"]["title"]
        rows = []
        for path, ops in spec["paths"].items():
            for method, op in ops.items():
                rows.append(f"| `{method.upper()}` | `{path}` | {op.get('summary', '')} |")
        d = svc_dir.name
        consumes = ", ".join(f"`{e}`" for e in info["consumes"]) or "none"
        topics = ("from " + ", ".join(info["topics"])) if info["topics"] else ""
        readme = f"""# {name}

{spec['info'].get('description', '')}.

Part of the Smart Hospital Platform (Milestone 3). Synthetic data only.

## Run locally
```bash
pip install -c ../../constraints.txt "../../common[redis]" -r requirements.txt
SERVICE_NAME={name} DATABASE_URL=sqlite:///./local.db BUS_BACKEND=memory uvicorn app.main:app --reload --port 8000
pytest -q tests                       # unit + contract tests
```
In the full stack use `docker compose up` (repository root) or `python scripts/dev_stack.py`.

## Data owned (database per service)
{', '.join(f'`{t}`' for t in info['tables'])}

`outbox`, `processed_events`, `failed_work` and `audit_log` come from the shared service template.

## Events
- **Publishes** (via the transactional outbox): {', '.join(f'`{e}`' for e in sorted(PRODUCES.get(d, []))) or 'none'}
- **Consumes** (idempotent; subscription `{name}`): {consumes} {topics}
- **Background jobs:** {', '.join(info['loops']) or 'outbox relay only'}

Schemas: `events/schemas/`. Catalogue: `events/catalogue.md`.

## API (versioned `/v1`; full contract in `openapi.json`)
| Method | Path | Summary |
|---|---|---|
{chr(10).join(rows)}

Every route validates the JWT and enforces the role matrix (section 6.2) and patient scope inside the service. Errors use
`{{"error": {{"code", "message", "correlation_id"}}}}` (see `monitoring/error_catalogue.md`).

## Operations
- Probes: `GET /health` (liveness), `GET /ready` (database + message bus)
- Telemetry: OpenTelemetry traces/metrics, JSON logs with `correlation_id` and `patient_ref` (never names)
- Migrations: `alembic upgrade head` (run by the pipeline as a Container Apps job)
- Image: `docker build -f services/{d}/Dockerfile .` (from the repository root)
"""
        (svc_dir / "README.md").write_text(readme)
        print(f"{d}: {len(rows)} operations, consumes {len(info['consumes'])} event types")


if __name__ == "__main__":
    main()
