from shcommon.db import utcnow
from sqlalchemy import JSON, Column, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class PatientChart(Base):
    __tablename__ = "charts"
    patient_id = Column(String(20), primary_key=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    current_admission_id = Column(String(20))


class Encounter(Base):
    __tablename__ = "encounters"
    id = Column(String(20), primary_key=True)
    patient_id = Column(String(20), nullable=False, index=True)
    appointment_id = Column(String(20), unique=True)
    admission_id = Column(String(20))
    doctor_id = Column(String(20))
    department = Column(String(30))
    status = Column(String(10), nullable=False, default="open")
    opened_at = Column(DateTime, nullable=False, default=utcnow)
    closed_at = Column(DateTime)


class Vitals(Base):
    __tablename__ = "vitals"
    id = Column(Integer, primary_key=True, autoincrement=True)
    encounter_id = Column(String(20), ForeignKey("encounters.id"), nullable=False, index=True)
    temp_c = Column(Float)
    pulse = Column(Integer)
    resp_rate = Column(Integer)
    bp_sys = Column(Integer)
    bp_dia = Column(Integer)
    spo2 = Column(Integer)
    recorded_by = Column(String(40), nullable=False)
    recorded_at = Column(DateTime, nullable=False, default=utcnow)


class Note(Base):
    __tablename__ = "notes"
    id = Column(Integer, primary_key=True, autoincrement=True)
    encounter_id = Column(String(20), ForeignKey("encounters.id"), nullable=False, index=True)
    kind = Column(String(20), nullable=False)  # complaint | findings | plan | triage | progress
    current_version = Column(Integer, nullable=False, default=1)
    author = Column(String(40), nullable=False)
    created_at = Column(DateTime, nullable=False, default=utcnow)


class NoteVersion(Base):
    """Amendments keep history: every version is kept, never overwritten."""
    __tablename__ = "note_versions"
    id = Column(Integer, primary_key=True, autoincrement=True)
    note_id = Column(Integer, ForeignKey("notes.id"), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    text = Column(Text, nullable=False)
    reason = Column(String(200))
    author = Column(String(40), nullable=False)
    created_at = Column(DateTime, nullable=False, default=utcnow)


class Diagnosis(Base):
    __tablename__ = "diagnoses"
    id = Column(Integer, primary_key=True, autoincrement=True)
    encounter_id = Column(String(20), ForeignKey("encounters.id"), nullable=False, index=True)
    code = Column(String(12), nullable=False)
    description = Column(String(200), nullable=False)
    author = Column(String(40), nullable=False)


class Allergy(Base):
    __tablename__ = "allergies"
    id = Column(Integer, primary_key=True, autoincrement=True)
    patient_id = Column(String(20), nullable=False, index=True)
    substance = Column(String(80), nullable=False)
    reaction = Column(String(120))
    severity = Column(String(10), nullable=False, default="moderate")
    recorded_by = Column(String(40), nullable=False)


class LabOrder(Base):
    __tablename__ = "lab_orders"
    id = Column(String(20), primary_key=True)
    encounter_id = Column(String(20), ForeignKey("encounters.id"), nullable=False, index=True)
    patient_id = Column(String(20), nullable=False, index=True)
    doctor_id = Column(String(20))
    tests = Column(JSON, nullable=False)
    status = Column(String(12), nullable=False, default="ordered")
    result_ref = Column(String(40))
    abnormal = Column(Integer, nullable=False, default=0)
    ordered_at = Column(DateTime, nullable=False, default=utcnow)


class Prescription(Base):
    __tablename__ = "prescriptions"
    id = Column(String(20), primary_key=True)
    encounter_id = Column(String(20), ForeignKey("encounters.id"), nullable=False, index=True)
    patient_id = Column(String(20), nullable=False, index=True)
    prescriber = Column(String(40), nullable=False)
    items = Column(JSON, nullable=False)
    status = Column(String(12), nullable=False, default="issued")
    issued_at = Column(DateTime, nullable=False, default=utcnow)


class SummaryDraft(Base):
    """AI-drafted encounter/discharge summaries. Saved only as draft; a doctor edits and approves."""
    __tablename__ = "summaries"
    id = Column(Integer, primary_key=True, autoincrement=True)
    encounter_id = Column(String(20), ForeignKey("encounters.id"), nullable=False, index=True)
    patient_id = Column(String(20), nullable=False, index=True)
    kind = Column(String(12), nullable=False)  # encounter | discharge
    content = Column(JSON, nullable=False)  # {"statements": [{"text": ..., "source": ...}], "ai_generated": true}
    status = Column(String(10), nullable=False, default="draft")
    created_by = Column(String(40), nullable=False)
    approved_by = Column(String(40))
    approved_at = Column(DateTime)
    created_at = Column(DateTime, nullable=False, default=utcnow)
