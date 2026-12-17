"""Database helpers. Each service owns its own database/schema (database per service).

Every service metadata also gets four infrastructure tables:
  outbox            - events written in the same transaction as the business change
  processed_events  - idempotent-consumer ledger (event_id, consumer)
  failed_work       - dead-lettered events / failed notifications / expired approvals to re-drive
  audit_log         - append-only audit of access to restricted data
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import JSON, Boolean, Column, DateTime, Integer, MetaData, String, Table, Text, UniqueConstraint, create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)  # stored as naive UTC


class InfraTables:
    def __init__(self, metadata: MetaData):
        self.outbox = Table(
            "outbox", metadata,
            Column("id", Integer, primary_key=True, autoincrement=True),
            Column("event_id", String(64), unique=True, nullable=False),
            Column("event_type", String(80), nullable=False),
            Column("topic", String(80), nullable=False),
            Column("payload", JSON, nullable=False),
            Column("status", String(16), nullable=False, default="pending", index=True),
            Column("attempts", Integer, nullable=False, default=0),
            Column("created_at", DateTime, nullable=False, default=utcnow),
            Column("sent_at", DateTime),
        )
        self.processed_events = Table(
            "processed_events", metadata,
            Column("event_id", String(64), primary_key=True),
            Column("consumer", String(80), primary_key=True),
            Column("processed_at", DateTime, nullable=False, default=utcnow),
        )
        self.failed_work = Table(
            "failed_work", metadata,
            Column("id", Integer, primary_key=True, autoincrement=True),
            Column("kind", String(40), nullable=False),  # dead_letter | notification | approval
            Column("reference", String(80), nullable=False),
            Column("error_code", String(40), nullable=False),
            Column("payload", JSON),
            Column("resolved", Boolean, nullable=False, default=False),
            Column("created_at", DateTime, nullable=False, default=utcnow),
            UniqueConstraint("kind", "reference", name="uq_failed_work_ref"),
        )
        self.audit_log = Table(
            "audit_log", metadata,
            Column("id", Integer, primary_key=True, autoincrement=True),
            Column("ts", DateTime, nullable=False, default=utcnow),
            Column("actor", String(80), nullable=False),
            Column("role", String(40), nullable=False),
            Column("action", String(20), nullable=False),  # read | write | approve | deny
            Column("resource_type", String(40), nullable=False),
            Column("resource_id", String(80)),
            Column("patient_ref", String(40)),
            Column("purpose", String(80)),
            Column("source", String(80)),
            Column("detail", Text),
        )


class Database:
    def __init__(self, url: str, base: type[DeclarativeBase]):
        kw: dict = {"pool_pre_ping": True, "future": True}
        if url.startswith("sqlite"):
            kw = {"connect_args": {"check_same_thread": False, "timeout": 30}}
            if url in ("sqlite://", "sqlite:///:memory:"):
                kw["poolclass"] = StaticPool
        self.url = url
        self.engine: Engine = create_engine(url, **kw)
        if url.startswith("sqlite"):
            from sqlalchemy import event

            @event.listens_for(self.engine, "connect")
            def _fk_on(dbapi_conn, _record):  # enforce foreign keys like PostgreSQL
                dbapi_conn.execute("PRAGMA foreign_keys=ON")
        self.SessionLocal = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.base = base
        self.infra = InfraTables(base.metadata) if "outbox" not in base.metadata.tables else _existing(base.metadata)

    def create_all(self) -> None:
        """Dev/test convenience. In Azure, schema changes run as Alembic migrations in the pipeline."""
        self.base.metadata.create_all(self.engine)

    @contextmanager
    def session(self) -> Iterator[Session]:
        s = self.SessionLocal()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    def dependency(self):
        def _dep() -> Iterator[Session]:
            with self.session() as s:
                yield s
        return _dep

    def ping(self) -> None:
        with self.engine.connect() as c:
            c.execute(text("SELECT 1"))


def _existing(md: MetaData) -> InfraTables:
    obj = InfraTables.__new__(InfraTables)
    for name in ("outbox", "processed_events", "failed_work", "audit_log"):
        setattr(obj, name, md.tables[name])
    return obj
