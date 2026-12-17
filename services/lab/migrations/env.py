"""Alembic environment: migrations are run as a controlled pipeline step (Phase 10, step 6)."""
import os

from alembic import context
from app.models import Base
from shcommon.db import Database
from sqlalchemy import create_engine, pool

Database("sqlite://", Base)  # registers outbox / processed_events / failed_work / audit_log on the metadata
target_metadata = Base.metadata
url = os.environ.get("DATABASE_URL", "sqlite:///./local.db")


def run_offline() -> None:
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_online() -> None:
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


run_offline() if context.is_offline_mode() else run_online()
