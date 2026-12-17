"""patient-service: Patient registration, demographics, consent and search."""
from __future__ import annotations

import os

os.environ.setdefault("SERVICE_NAME", "patient-service")

from shcommon.app_factory import ServiceRuntime  # noqa: E402
from shcommon.bus import EventBus  # noqa: E402

from . import api  # noqa: E402
from .models import Base  # noqa: E402

SERVICE = "patient-service"


def create_app(database_url: str | None = None, bus: EventBus | None = None, start_workers: bool | None = None):
    rt = ServiceRuntime(SERVICE, Base, database_url, bus, start_workers)
    routers = [api.build_router(rt)]
    if hasattr(api, "register_handlers"):
        api.register_handlers(rt)
    if hasattr(api, "register_loops"):
        api.register_loops(rt)
    return rt.build_app(routers, seed=getattr(api, "seed", None), description="Patient registration, demographics, consent and search")


app = create_app() if os.environ.get("SH_SKIP_MODULE_APP") != "1" else None
