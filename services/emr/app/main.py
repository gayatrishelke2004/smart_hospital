"""emr-service: Clinical records: encounters, vitals, notes, allergies, orders, prescriptions."""
from __future__ import annotations

import os

os.environ.setdefault("SERVICE_NAME", "emr-service")

from shcommon.app_factory import ServiceRuntime  # noqa: E402
from shcommon.bus import EventBus  # noqa: E402

from . import api  # noqa: E402
from .models import Base  # noqa: E402

SERVICE = "emr-service"


def create_app(database_url: str | None = None, bus: EventBus | None = None, start_workers: bool | None = None):
    rt = ServiceRuntime(SERVICE, Base, database_url, bus, start_workers)
    routers = [api.build_router(rt)]
    if hasattr(api, "register_handlers"):
        api.register_handlers(rt)
    if hasattr(api, "register_loops"):
        api.register_loops(rt)
    return rt.build_app(routers, seed=getattr(api, "seed", None), description="Clinical records: encounters, vitals, notes, allergies, orders, prescriptions")


app = create_app() if os.environ.get("SH_SKIP_MODULE_APP") != "1" else None
