from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Time, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Department(Base):
    __tablename__ = "departments"
    id = Column(String(20), primary_key=True)  # e.g. dermatology
    name = Column(String(80), nullable=False)
    block = Column(String(20), nullable=False)


class Doctor(Base):
    __tablename__ = "doctors"
    id = Column(String(20), primary_key=True)  # D-001
    display_name = Column(String(80), nullable=False)
    department_id = Column(String(20), ForeignKey("departments.id"), nullable=False, index=True)
    active = Column(Boolean, nullable=False, default=True)


class ScheduleRule(Base):
    __tablename__ = "schedule_rules"
    id = Column(Integer, primary_key=True, autoincrement=True)
    doctor_id = Column(String(20), ForeignKey("doctors.id"), nullable=False, index=True)
    weekday = Column(Integer, nullable=False)  # 0=Mon
    start_time = Column(Time, nullable=False)
    end_time = Column(Time, nullable=False)
    slot_minutes = Column(Integer, nullable=False, default=15)


class Slot(Base):
    __tablename__ = "slots"
    id = Column(String(40), primary_key=True)  # SL-D-001-202612181030
    doctor_id = Column(String(20), ForeignKey("doctors.id"), nullable=False)
    department_id = Column(String(20), nullable=False, index=True)
    start = Column(DateTime, nullable=False, index=True)
    end = Column(DateTime, nullable=False)
    status = Column(String(10), nullable=False, default="available")  # available | blocked
    booked = Column(Boolean, nullable=False, default=False)  # informational, from Appointment events
    __table_args__ = (UniqueConstraint("doctor_id", "start", name="uq_slot_doctor_start"),)
