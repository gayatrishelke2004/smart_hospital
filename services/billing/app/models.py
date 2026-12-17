from shcommon.db import utcnow
from sqlalchemy import JSON, Column, DateTime, Float, Integer, String
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Tariff(Base):
    __tablename__ = "tariffs"
    code = Column(String(20), primary_key=True)
    description = Column(String(120), nullable=False)
    amount = Column(Float, nullable=False)
    kind = Column(String(12), nullable=False)  # consultation | lab | bed | procedure | registration


class Charge(Base):
    __tablename__ = "charges"
    id = Column(Integer, primary_key=True, autoincrement=True)
    patient_id = Column(String(20), nullable=False, index=True)
    source = Column(String(80), nullable=False, unique=True)  # event id + line, makes charge capture idempotent
    kind = Column(String(12), nullable=False)
    code = Column(String(20), nullable=False)
    description = Column(String(120), nullable=False)
    quantity = Column(Float, nullable=False, default=1)
    unit_amount = Column(Float, nullable=False)
    amount = Column(Float, nullable=False)
    tax_rate = Column(Float, nullable=False, default=0.0)
    encounter_id = Column(String(20))
    admission_id = Column(String(20), index=True)
    invoice_id = Column(String(20), index=True)
    status = Column(String(10), nullable=False, default="open")  # open | invoiced | voided
    at = Column(DateTime, nullable=False, default=utcnow)


class Stay(Base):
    __tablename__ = "stays"
    admission_id = Column(String(20), primary_key=True)
    patient_id = Column(String(20), nullable=False)
    ward = Column(String(30))
    daily_rate = Column(Float, nullable=False)
    admitted_at = Column(DateTime, nullable=False)
    discharged_at = Column(DateTime)


class Invoice(Base):
    __tablename__ = "invoices"
    id = Column(String(20), primary_key=True)
    patient_id = Column(String(20), nullable=False, index=True)
    type = Column(String(4), nullable=False)  # opd | ipd
    admission_id = Column(String(20))
    subtotal = Column(Float, nullable=False)
    tax = Column(Float, nullable=False)
    total = Column(Float, nullable=False)
    paid = Column(Float, nullable=False, default=0.0)
    status = Column(String(16), nullable=False, default="issued")  # issued | partially_paid | paid
    document_ref = Column(String(200))
    created_at = Column(DateTime, nullable=False, default=utcnow)


class Payment(Base):
    __tablename__ = "payments"
    id = Column(Integer, primary_key=True, autoincrement=True)
    invoice_id = Column(String(20), nullable=False, index=True)
    amount = Column(Float, nullable=False)
    method = Column(String(12), nullable=False)
    at = Column(DateTime, nullable=False, default=utcnow)


class Claim(Base):
    __tablename__ = "claims"
    id = Column(String(20), primary_key=True)
    invoice_id = Column(String(20), nullable=False, index=True)
    insurer = Column(String(40), nullable=False)
    status = Column(String(12), nullable=False)  # prechecked | submitted | accepted | rejected
    findings = Column(JSON, nullable=False)
    documents = Column(JSON, nullable=False)
    diagnosis_codes = Column(JSON, nullable=False)
    submitted_by = Column(String(40))
    insurer_reference = Column(String(40))
    created_at = Column(DateTime, nullable=False, default=utcnow)
