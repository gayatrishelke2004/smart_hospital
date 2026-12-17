from shcommon.db import utcnow
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Ward(Base):
    __tablename__ = "wards"
    id = Column(String(20), primary_key=True)
    name = Column(String(60), nullable=False)
    ward_type = Column(String(20), nullable=False)  # general | icu | paediatric | maternity


class Bed(Base):
    __tablename__ = "beds"
    id = Column(String(20), primary_key=True)
    ward_id = Column(String(20), ForeignKey("wards.id"), nullable=False, index=True)
    label = Column(String(20), nullable=False)
    status = Column(String(12), nullable=False, default="available")  # available | occupied | cleaning | maintenance
    # unique: a bed can belong to one admission (patient) at a time
    current_admission_id = Column(String(20), unique=True)
    version = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {"version_id_col": version}


class Admission(Base):
    __tablename__ = "admissions"
    id = Column(String(20), primary_key=True)
    patient_id = Column(String(20), nullable=False, index=True)
    bed_id = Column(String(20), nullable=False)
    ward_id = Column(String(20), nullable=False)
    status = Column(String(12), nullable=False, default="admitted")  # admitted | discharged | cancelled
    admitted_by = Column(String(40), nullable=False)
    admitted_at = Column(DateTime, nullable=False, default=utcnow)
    discharged_at = Column(DateTime)


class Transfer(Base):
    __tablename__ = "transfers"
    id = Column(Integer, primary_key=True, autoincrement=True)
    admission_id = Column(String(20), nullable=False, index=True)
    from_bed = Column(String(20), nullable=False)
    to_bed = Column(String(20), nullable=False)
    by = Column(String(40), nullable=False)
    at = Column(DateTime, nullable=False, default=utcnow)
