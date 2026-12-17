#!/usr/bin/env python3
"""Create a new service from templates/service (Phase 3, step 4).

    python scripts/create_service.py radiology radiology-service "Imaging orders and reports"

Every new service starts with the same standards: JSON logs, telemetry, health probes,
auth, outbox, consumers, error format, Dockerfile, Alembic migrations and tests.
With --infra-only it adds Dockerfile/alembic/migrations to an existing service directory.
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "templates" / "service"
INFRA_FILES = ["Dockerfile", "alembic.ini", "migrations/env.py", "migrations/script.py.mako"]


def render(text: str, d: str, name: str, desc: str) -> str:
    return text.replace("__SERVICE_DIR__", d).replace("__SERVICE_NAME__", name).replace("__DESCRIPTION__", desc)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("directory")
    p.add_argument("service_name")
    p.add_argument("description")
    p.add_argument("--infra-only", action="store_true")
    a = p.parse_args()
    target = ROOT / "services" / a.directory
    if target.exists() and not a.infra_only:
        raise SystemExit(f"{target} already exists")
    files = INFRA_FILES if a.infra_only else [str(f.relative_to(TEMPLATE)) for f in TEMPLATE.rglob("*") if f.is_file()]
    for rel in files:
        src, dst = TEMPLATE / rel, target / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix in (".py", ".ini", ".mako", ".txt", ".md", "") or src.name == "Dockerfile":
            dst.write_text(render(src.read_text(), a.directory, a.service_name, a.description))
        else:
            shutil.copy2(src, dst)
    (target / "migrations" / "versions").mkdir(parents=True, exist_ok=True)
    print(f"created {target.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
