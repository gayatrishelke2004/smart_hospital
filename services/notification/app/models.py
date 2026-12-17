from shcommon.db import utcnow
from sqlalchemy import JSON, Column, DateTime, Integer, String
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Template(Base):
    __tablename__ = "templates"
    code = Column(String(40), primary_key=True)
    subject = Column(String(120), nullable=False)
    body = Column(String(600), nullable=False)  # placeholders only; no clinical content


class Notification(Base):
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True, autoincrement=True)
    idempotency_key = Column(String(120), unique=True, nullable=False)  # a repeated event never sends twice
    recipient_type = Column(String(10), nullable=False)  # patient | staff
    recipient_id = Column(String(40), nullable=False, index=True)
    channel = Column(String(8))  # sms | email | pager (resolved at send time if empty)
    template = Column(String(40), nullable=False)
    variables = Column(JSON, nullable=False)
    group_key = Column(String(60), index=True)  # e.g. appointment id, to cancel pending reminders
    priority = Column(String(8), nullable=False, default="normal")  # normal | urgent
    status = Column(String(10), nullable=False, default="scheduled")  # scheduled | sent | failed | dead | cancelled
    scheduled_for = Column(DateTime, nullable=False, default=utcnow, index=True)
    attempts = Column(Integer, nullable=False, default=0)
    last_error = Column(String(60))
    provider_ref = Column(String(60))
    sent_at = Column(DateTime)
    created_at = Column(DateTime, nullable=False, default=utcnow)
