"""__SERVICE_NAME__: __DESCRIPTION__."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from shcommon.app_factory import ServiceRuntime
from shcommon.audit import audit
from shcommon.auth import User, require_role
from shcommon.errors import NotFoundError
from sqlalchemy.orm import Session

from .models import Item


class ItemIn(BaseModel):
    label: str = Field(min_length=1, max_length=80)


def build_router(rt: ServiceRuntime) -> APIRouter:
    r = APIRouter(prefix="/v1/items", tags=["items"])

    @r.post("", status_code=201)
    def create(body: ItemIn, user: User = Depends(require_role("administrator")), s: Session = Depends(rt.session())) -> dict:
        item = Item(id="I-" + uuid.uuid4().hex[:8], label=body.label)
        s.add(item)
        audit(s, rt.db, user, "write", "item", item.id)
        return {"id": item.id, "label": item.label}

    @r.get("/{item_id}")
    def get(item_id: str, user: User = Depends(require_role("administrator")), s: Session = Depends(rt.session())) -> dict:
        item = s.get(Item, item_id)
        if not item:
            raise NotFoundError("Item not found")
        return {"id": item.id, "label": item.label}

    return r


# Optional hooks picked up by app/main.py:
#   seed(session)            - synthetic reference data
#   register_handlers(rt)    - @rt.consumer.on("EventType", "topic") idempotent event handlers
#   register_loops(rt)       - rt.add_loop(name, fn, interval_s) background jobs
