from shcommon.db import utcnow
from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Patient(Base):
    __tablename__ = "patients"
    id = Column(String(20), primary_key=True)  # P-000123
    first_name = Column(String(80), nullable=False)
    last_name = Column(String(80), nullable=False)
    date_of_birth = Column(Date, nullable=False)
    sex = Column(String(10), nullable=False)
    phone = Column(String(20), nullable=False)
    email = Column(String(120))
    address = Column(String(250))
    insurance_id = Column(String(40))
    preferred_language = Column(String(10), default="en")
    reminder_channel = Column(String(10), default="sms")
    created_at = Column(DateTime, default=utcnow, nullable=False)
    updated_at = Column(DateTime, default=utcnow, nullable=False)
    __table_args__ = (UniqueConstraint("first_name", "last_name", "date_of_birth", "phone", name="uq_patient_identity"),)


class Consent(Base):
    __tablename__ = "consents"
    id = Column(Integer, primary_key=True, autoincrement=True)
    patient_id = Column(String(20), ForeignKey("patients.id"), nullable=False, index=True)
    kind = Column(String(40), nullable=False)  # treatment | data_processing | reminders | ai_assistance
    granted = Column(Boolean, nullable=False)
    recorded_at = Column(DateTime, default=utcnow, nullable=False)
    recorded_by = Column(String(40), nullable=False)
