from shcommon.db import utcnow
from sqlalchemy import Column, Date, DateTime, Integer, String
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Appointment(Base):
    __tablename__ = "appointments"
    id = Column(String(20), primary_key=True)  # A-0001021
    patient_id = Column(String(20), nullable=False, index=True)
    doctor_id = Column(String(20), nullable=False, index=True)
    department = Column(String(30), nullable=False, index=True)
    slot_id = Column(String(40), nullable=False)
    slot_start = Column(DateTime, nullable=False, index=True)
    # booked | checked_in | in_consultation | completed | cancelled | no_show
    status = Column(String(20), nullable=False, default="booked")
    channel = Column(String(12), nullable=False, default="portal")  # agent | portal | reception
    version = Column(Integer, nullable=False, default=1)  # optimistic concurrency
    created_at = Column(DateTime, nullable=False, default=utcnow)
    checked_in_at = Column(DateTime)
    consultation_started_at = Column(DateTime)
    __mapper_args__ = {"version_id_col": version}


class SlotLock(Base):
    """One row per booked slot. The primary key makes double booking impossible, even
    under concurrent requests: the second insert fails and the API returns 409."""
    __tablename__ = "slot_locks"
    slot_id = Column(String(40), primary_key=True)
    appointment_id = Column(String(20), nullable=False)
    locked_at = Column(DateTime, nullable=False, default=utcnow)


class SlotCache(Base):
    """Read model of slots seen in searches; lets booking continue if Doctor service is degraded."""
    __tablename__ = "slot_cache"
    slot_id = Column(String(40), primary_key=True)
    doctor_id = Column(String(20), nullable=False)
    department = Column(String(30), nullable=False)
    start = Column(DateTime, nullable=False)
    end = Column(DateTime, nullable=False)


class WaitlistEntry(Base):
    __tablename__ = "waitlist"
    id = Column(Integer, primary_key=True, autoincrement=True)
    patient_id = Column(String(20), nullable=False, index=True)
    department = Column(String(30), nullable=False, index=True)
    preferred_date = Column(Date, nullable=False)
    status = Column(String(12), nullable=False, default="waiting")  # waiting | offered | booked | expired
    offered_slot_id = Column(String(40))
    created_at = Column(DateTime, nullable=False, default=utcnow)
