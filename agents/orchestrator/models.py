from shcommon.db import utcnow
from sqlalchemy import JSON, Boolean, Column, DateTime, Integer, String
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class ApprovalTask(Base):
    """Human-in-the-loop queue. The workflow (LangGraph thread) is paused until a decision."""
    __tablename__ = "approvals"
    id = Column(Integer, primary_key=True, autoincrement=True)
    thread_id = Column(String(80), nullable=False, index=True)
    agent = Column(String(40), nullable=False)
    action = Column(String(40), nullable=False)
    role_required = Column(String(30), nullable=False, index=True)
    payload = Column(JSON, nullable=False)
    summary = Column(String(300), nullable=False)
    patient_ref = Column(String(40))
    status = Column(String(10), nullable=False, default="pending", index=True)  # pending | approved | rejected | expired
    requested_by = Column(String(40), nullable=False)
    requested_at = Column(DateTime, nullable=False, default=utcnow)
    expires_at = Column(DateTime, nullable=False)
    decided_by = Column(String(40))
    decided_at = Column(DateTime)
    reason = Column(String(300))
    result = Column(JSON)


class Conversation(Base):
    """Owner of a conversation thread (privacy: only the owner may continue it)."""
    __tablename__ = "conversations"
    id = Column(String(64), primary_key=True)
    owner_sub = Column(String(40), nullable=False)
    agent = Column(String(40))
    created_at = Column(DateTime, nullable=False, default=utcnow)


class Preference(Base):
    """Long-term memory: only non-clinical preferences, only with consent."""
    __tablename__ = "preferences"
    patient_id = Column(String(20), primary_key=True)
    consent = Column(Boolean, nullable=False, default=False)
    language = Column(String(10))
    reminder_channel = Column(String(10))
    updated_at = Column(DateTime, nullable=False, default=utcnow)
