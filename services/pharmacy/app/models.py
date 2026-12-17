from shcommon.db import utcnow
from sqlalchemy import JSON, Column, DateTime, Float, Integer, String
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Drug(Base):
    __tablename__ = "drugs"
    code = Column(String(20), primary_key=True)
    name = Column(String(80), nullable=False)
    drug_class = Column(String(40), nullable=False)  # used for allergy class matching
    strength_mg = Column(Float, nullable=False)
    max_daily_mg = Column(Float, nullable=False)
    unit_price = Column(Float, nullable=False)
    category = Column(String(30), nullable=False)
    stock = Column(Integer, nullable=False, default=0)  # units (tablets/capsules)
    reorder_level = Column(Integer, nullable=False, default=50)


class StockMovement(Base):
    __tablename__ = "stock_movements"
    id = Column(Integer, primary_key=True, autoincrement=True)
    drug_code = Column(String(20), nullable=False, index=True)
    delta = Column(Integer, nullable=False)
    reason = Column(String(20), nullable=False)  # dispense | receive | adjust
    reference = Column(String(40))
    at = Column(DateTime, nullable=False, default=utcnow)


class QueueItem(Base):
    __tablename__ = "verification_queue"
    prescription_id = Column(String(20), primary_key=True)
    patient_id = Column(String(20), nullable=False, index=True)
    items = Column(JSON, nullable=False)
    status = Column(String(12), nullable=False, default="pending")  # pending | verified | rejected | dispensed
    safety_warnings = Column(JSON)  # from the Pharmacy Safety Agent, each with a source citation
    decision = Column(String(10))  # approve | override | reject
    decision_reason = Column(String(300))
    verified_by = Column(String(40))
    received_at = Column(DateTime, nullable=False, default=utcnow)
    verified_at = Column(DateTime)


class Dispense(Base):
    __tablename__ = "dispenses"
    id = Column(Integer, primary_key=True, autoincrement=True)
    prescription_id = Column(String(20), nullable=False, unique=True)
    items = Column(JSON, nullable=False)
    total_price = Column(Float, nullable=False)
    dispensed_by = Column(String(40), nullable=False)
    at = Column(DateTime, nullable=False, default=utcnow)
