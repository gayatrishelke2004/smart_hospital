"""Request-scoped context: correlation id and the authenticated caller."""
from __future__ import annotations

import uuid
from contextvars import ContextVar
from typing import Any

correlation_id_var: ContextVar[str | None] = ContextVar("correlation_id", default=None)
current_user_var: ContextVar[Any] = ContextVar("current_user", default=None)


def new_correlation_id() -> str:
    return "c-" + uuid.uuid4().hex[:12]


def get_correlation_id() -> str:
    cid = correlation_id_var.get()
    if not cid:
        cid = new_correlation_id()
        correlation_id_var.set(cid)
    return cid


def set_correlation_id(cid: str | None) -> None:
    correlation_id_var.set(cid or new_correlation_id())
