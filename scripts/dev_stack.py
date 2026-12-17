#!/usr/bin/env python3
"""Run the whole platform as local processes (no Docker): SQLite per service, Redis Streams bus.

    redis-server &                      # needs a local Redis (or: docker run -p 6379:6379 redis:7)
    python scripts/dev_stack.py         # gateway on http://localhost:8080, Ctrl+C stops everything
    python tests/e2e/scenarios.py --gateway http://localhost:8080

Every service, the MCP servers, the seven agents (A2A) and the orchestrator run as separate
uvicorn processes, exactly as in docker-compose, so MCP, A2A and events are exercised for real.
Logs go to .devstack/logs/<name>.log.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".devstack"
SERVICES = [("identity", 8101), ("patient", 8102), ("doctor_staff", 8103), ("appointment", 8104), ("emr", 8105),
            ("lab", 8106), ("pharmacy", 8107), ("billing", 8108), ("bed_ward", 8109), ("notification", 8110)]
AGENTS = [("concierge", 8131), ("triage", 8132), ("clinical_docs", 8133), ("lab_results", 8134), ("pharmacy_safety", 8135),
          ("billing_insurance", 8136), ("operations", 8137)]
MCP_PORT, ORCH_PORT, GW_PORT = 8120, 8130, int(os.environ.get("GATEWAY_PORT", "8080"))


def base_env() -> dict:
    env = dict(os.environ)
    env.update({
        "BUS_BACKEND": "redis", "REDIS_URL": os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        "JWT_SECRET": os.environ.get("JWT_SECRET", "dev-stack-secret-0123456789abcdef0123456789"),
        "PATIENT_REF_HMAC_KEY": os.environ.get("PATIENT_REF_HMAC_KEY", "dev-stack-hmac"), "LOG_LEVEL": "INFO",
        "PYTHONPATH": f"{ROOT}{os.pathsep}{ROOT / 'common'}", "INVOICE_DIR": str(STATE / "invoices"),
        "OUTBOX_RELAY_INTERVAL_S": "0.3", "AGENT_TOOLS": "mcp", "KNOWLEDGE_DIR": str(ROOT / "data" / "knowledge"),
    })
    for d, port in SERVICES:
        env[f"{d.upper()}_SERVICE_URL"] = f"http://127.0.0.1:{port}"
    for srv in ("appointment", "patient", "emr", "lab", "pharmacy", "billing", "operations"):
        env[f"MCP_{srv.upper()}_URL"] = f"http://127.0.0.1:{MCP_PORT}/{srv}/mcp"
    for a, port in AGENTS:
        env[f"A2A_{a.upper()}_URL"] = f"http://127.0.0.1:{port}/"
    env["ORCHESTRATOR_SERVICE_URL"] = f"http://127.0.0.1:{ORCH_PORT}"
    return env


def start(name: str, module: str, port: int, cwd: Path, extra: dict) -> subprocess.Popen:
    env = {**base_env(), **extra}
    log = open(STATE / "logs" / f"{name}.log", "w")
    return subprocess.Popen([sys.executable, "-m", "uvicorn", module, "--host", "127.0.0.1", "--port", str(port), "--no-access-log"],
                            cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT)


def wait_healthy(port: int, timeout: float = 60) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1)
            return True
        except Exception:
            time.sleep(0.3)
    return False


def main() -> None:
    (STATE / "logs").mkdir(parents=True, exist_ok=True)
    (STATE / "db").mkdir(exist_ok=True)
    procs: list[tuple[str, subprocess.Popen, int]] = []
    for d, port in SERVICES:
        name = d.replace("_", "-") + "-service"
        db = STATE / "db" / f"{d}.db"
        procs.append((name, start(name, "app.main:app", port, ROOT / "services" / d,
                                  {"SERVICE_NAME": name, "DATABASE_URL": f"sqlite:///{db}"}), port))
    procs.append(("mcp-servers", start("mcp-servers", "agents.mcp_servers.servers:app", MCP_PORT, ROOT, {"SERVICE_NAME": "mcp-servers"}), MCP_PORT))
    for a, port in AGENTS:
        name = f"agent-{a.replace('_', '-')}"
        procs.append((name, start(name, f"agents.{a}.app:app", port, ROOT, {"SERVICE_NAME": name, "A2A_PUBLIC_URL": f"http://127.0.0.1:{port}/"}), port))
    procs.append(("orchestrator", start("orchestrator", "agents.orchestrator.app:app", ORCH_PORT, ROOT,
                                        {"SERVICE_NAME": "orchestrator", "DATABASE_URL": f"sqlite:///{STATE / 'db' / 'orchestrator.db'}"}), ORCH_PORT))
    procs.append(("api-gateway", start("api-gateway", "app.main:app", GW_PORT, ROOT / "gateway", {"SERVICE_NAME": "api-gateway"}), GW_PORT))
    bad = [n for n, _p, port in procs if not wait_healthy(port)]
    if bad:
        print(f"not healthy: {bad} (see .devstack/logs)")
    else:
        print(f"all {len(procs)} processes healthy. Gateway: http://localhost:{GW_PORT}  (Ctrl+C to stop)")
    if os.environ.get("DEVSTACK_DETACH") == "1":
        (STATE / "pids").write_text("\n".join(str(p.pid) for _n, p, _ in procs))
        return
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for _n, p, _ in procs:
            p.send_signal(signal.SIGTERM)


if __name__ == "__main__":
    main()
