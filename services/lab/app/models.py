from shcommon.db import utcnow
from sqlalchemy import JSON, Column, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class ReferenceRange(Base):
    __tablename__ = "reference_ranges"
    test_code = Column(String(12), primary_key=True)
    name = Column(String(80), nullable=False)
    unit = Column(String(20), nullable=False)
    low = Column(Float, nullable=False)
    high = Column(Float, nullable=False)
    critical_low = Column(Float)
    critical_high = Column(Float)
    test_group = Column(String(20), nullable=False)  # haematology | biochemistry | cardiac


class LabOrder(Base):
    __tablename__ = "lab_orders"
    id = Column(String(20), primary_key=True)  # order id issued by EMR
    encounter_id = Column(String(20))
    patient_id = Column(String(20), nullable=False, index=True)
    doctor_id = Column(String(20))
    tests = Column(JSON, nullable=False)  # expanded analyte codes
    status = Column(String(12), nullable=False, default="ordered")  # ordered | collected | resulted
    ordered_at = Column(DateTime, nullable=False, default=utcnow)
    collected_at = Column(DateTime)
    resulted_at = Column(DateTime)


class LabResult(Base):
    __tablename__ = "lab_results"
    id = Column(Integer, primary_key=True, autoincrement=True)
    order_id = Column(String(20), nullable=False, index=True)
    test_code = Column(String(12), nullable=False)
    value = Column(Float, nullable=False)
    unit = Column(String(20), nullable=False)
    flag = Column(String(14), nullable=False)  # normal | low | high | critical_low | critical_high
    entered_by = Column(String(40), nullable=False)
    entered_at = Column(DateTime, nullable=False, default=utcnow)


class CriticalAlert(Base):
    __tablename__ = "critical_alerts"
    id = Column(Integer, primary_key=True, autoincrement=True)
    order_id = Column(String(20), nullable=False, index=True)
    patient_id = Column(String(20), nullable=False)
    doctor_id = Column(String(20))
    test_code = Column(String(12), nullable=False)
    status = Column(String(14), nullable=False, default="raised")  # raised | sent | acknowledged | late
    raised_at = Column(DateTime, nullable=False, default=utcnow)
    sent_at = Column(DateTime)
    acknowledged_at = Column(DateTime)
    acknowledged_by = Column(String(40))


class Explanation(Base):
    """Patient-friendly explanation drafted by the Lab Results Agent; released only by a doctor."""
    __tablename__ = "explanations"
    id = Column(Integer, primary_key=True, autoincrement=True)
    order_id = Column(String(20), nullable=False, index=True)
    patient_id = Column(String(20), nullable=False, index=True)
    text = Column(Text, nullable=False)
    status = Column(String(10), nullable=False, default="draft")  # draft | released | rejected
    created_by = Column(String(40), nullable=False)
    released_by = Column(String(40))
    released_at = Column(DateTime)
