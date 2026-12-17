"""notification-service: Templates, reminders and alerts via mock SMS and email."""
from __future__ import annotations

import os

os.environ.setdefault("SERVICE_NAME", "notification-service")

from shcommon.app_factory import ServiceRuntime  # noqa: E402
from shcommon.bus import EventBus  # noqa: E402

from . import api  # noqa: E402
from .models import Base  # noqa: E402

SERVICE = "notification-service"


def create_app(database_url: str | None = None, bus: EventBus | None = None, start_workers: bool | None = None):
    rt = ServiceRuntime(SERVICE, Base, database_url, bus, start_workers)
    routers = [api.build_router(rt)]
    if hasattr(api, "register_handlers"):
        api.register_handlers(rt)
    if hasattr(api, "register_loops"):
        api.register_loops(rt)
    return rt.build_app(routers, seed=getattr(api, "seed", None), description="Templates, reminders and alerts via mock SMS and email")


app = create_app() if os.environ.get("SH_SKIP_MODULE_APP") != "1" else None
