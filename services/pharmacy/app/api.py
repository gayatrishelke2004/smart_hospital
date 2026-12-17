"""Pharmacy and Inventory service (PHA-1): verification queue from PrescriptionIssued,
pharmacist approve/override (with reason)/reject, dispensing with stock control, reorder alerts."""
from __future__ import annotations

import math

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, model_validator
from shcommon.app_factory import ServiceRuntime
from shcommon.audit import audit
from shcommon.auth import User, require_role
from shcommon.db import utcnow
from shcommon.errors import ConflictError, NotFoundError, ValidationError
from shcommon.outbox import publish_event
from shcommon.telemetry import M
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Dispense, Drug, QueueItem, StockMovement

FREQ_PER_DAY = {"OD": 1, "BD": 2, "TDS": 3, "QID": 4, "HS": 1, "SOS": 1, "STAT": 1}

# synthetic catalogue (fictional prices, INR)
DRUGS = [
    ("AMOX500", "Amoxicillin 500 mg capsule", "penicillin", 500, 3000, 6.5, "antibiotic", 400, 100),
    ("AZI500", "Azithromycin 500 mg tablet", "macrolide", 500, 500, 22.0, "antibiotic", 120, 40),
    ("CLAR500", "Clarithromycin 500 mg tablet", "macrolide", 500, 1000, 30.0, "antibiotic", 60, 30),
    ("PCM500", "Paracetamol 500 mg tablet", "analgesic", 500, 4000, 1.2, "analgesic", 2000, 300),
    ("IBU400", "Ibuprofen 400 mg tablet", "nsaid", 400, 2400, 2.0, "analgesic", 800, 200),
    ("ASP75", "Aspirin 75 mg tablet", "nsaid", 75, 300, 0.8, "cardiac", 900, 200),
    ("WARF5", "Warfarin 5 mg tablet", "anticoagulant", 5, 15, 4.5, "cardiac", 45, 50),
    ("ATOR20", "Atorvastatin 20 mg tablet", "statin", 20, 80, 6.0, "cardiac", 500, 100),
    ("SIMV40", "Simvastatin 40 mg tablet", "statin", 40, 80, 5.0, "cardiac", 300, 100),
    ("MET500", "Metformin 500 mg tablet", "biguanide", 500, 2550, 1.5, "diabetes", 1500, 300),
    ("LISI10", "Lisinopril 10 mg tablet", "ace_inhibitor", 10, 80, 3.0, "cardiac", 400, 100),
    ("OMEP20", "Omeprazole 20 mg capsule", "ppi", 20, 40, 2.5, "gastro", 700, 150),
    ("CETZ10", "Cetirizine 10 mg tablet", "antihistamine", 10, 10, 1.0, "allergy", 600, 100),
    ("PRED10", "Prednisolone 10 mg tablet", "corticosteroid", 10, 60, 2.2, "steroid", 250, 60),
]


def seed(s: Session) -> None:
    for code, name, cls, strength, maxd, price, cat, stock, reorder in DRUGS:
        if not s.get(Drug, code):
            s.add(Drug(code=code, name=name, drug_class=cls, strength_mg=strength, max_daily_mg=maxd, unit_price=price,
                       category=cat, stock=stock, reorder_level=reorder))


def units_needed(item: dict, drug: Drug) -> int:
    per_dose = max(1, math.ceil(item["dose_mg"] / drug.strength_mg))
    return per_dose * FREQ_PER_DAY.get(item["frequency"], 1) * int(item["days"])


class WarningsIn(BaseModel):
    warnings: list[dict] = Field(default_factory=list)  # [{"type","severity","message","source"}]


class VerifyIn(BaseModel):
    decision: str = Field(pattern="^(approve|override|reject)$")
    reason: str | None = Field(None, max_length=300)
    adjusted_items: list[dict] | None = None

    @model_validator(mode="after")
    def _reason(self):
        if self.decision in ("override", "reject") and not (self.reason and len(self.reason.strip()) >= 5):
            raise ValueError("a reason (min 5 chars) is required to override or reject")
        return self


class DispenseIn(BaseModel):
    prescription_id: str


class ReceiveIn(BaseModel):
    quantity: int = Field(gt=0, le=100000)


def q_dict(q: QueueItem) -> dict:
    return {"prescription_id": q.prescription_id, "patient_id": q.patient_id, "items": q.items, "status": q.status,
            "safety_warnings": q.safety_warnings or [], "decision": q.decision, "decision_reason": q.decision_reason}


def drug_dict(d: Drug) -> dict:
    return {"code": d.code, "name": d.name, "class": d.drug_class, "strength_mg": d.strength_mg, "max_daily_mg": d.max_daily_mg,
            "unit_price": d.unit_price, "stock": d.stock, "reorder_level": d.reorder_level, "low": d.stock <= d.reorder_level}


def build_router(rt: ServiceRuntime) -> APIRouter:
    r = APIRouter(prefix="/v1/pharmacy", tags=["pharmacy"])
    db = rt.db

    def item_or_404(s: Session, rx: str) -> QueueItem:
        q = s.get(QueueItem, rx)
        if not q:
            raise NotFoundError("Prescription not in pharmacy queue")
        return q

    @r.get("/queue")
    def queue(status: str = "pending", user: User = Depends(require_role("pharmacist")), s: Session = Depends(rt.session())) -> list[dict]:
        return [q_dict(q) for q in s.execute(select(QueueItem).where(QueueItem.status == status).order_by(QueueItem.received_at)).scalars()]

    @r.get("/queue/{rx}")
    def queue_item(rx: str, user: User = Depends(require_role("pharmacist", "system")), s: Session = Depends(rt.session())) -> dict:
        q = item_or_404(s, rx)
        audit(s, db, user, "read", "prescription", rx, patient_id=q.patient_id)
        return q_dict(q)

    @r.post("/queue/{rx}/warnings")
    def attach_warnings(rx: str, body: WarningsIn, user: User = Depends(require_role("system")), s: Session = Depends(rt.session())) -> dict:
        q = item_or_404(s, rx)
        q.safety_warnings = body.warnings
        return q_dict(q)

    @r.post("/queue/{rx}/verify")
    def verify(rx: str, body: VerifyIn, user: User = Depends(require_role("pharmacist")), s: Session = Depends(rt.session())) -> dict:
        q = item_or_404(s, rx)
        if q.status != "pending":
            raise ConflictError(f"Prescription already {q.status}")
        severe = [w for w in (q.safety_warnings or []) if w.get("severity") in ("high", "severe")]
        if body.decision == "approve" and severe:
            raise ValidationError("High-severity warnings exist: override with a reason or reject")
        if body.adjusted_items:
            q.items = body.adjusted_items
        q.status = "rejected" if body.decision == "reject" else "verified"
        q.decision, q.decision_reason, q.verified_by, q.verified_at = body.decision, body.reason, user.sub, utcnow()
        audit(s, db, user, "approve" if body.decision != "reject" else "deny", "prescription", rx, patient_id=q.patient_id,
              purpose="verification", detail=f"decision={body.decision}")
        return q_dict(q)

    @r.post("/dispense", status_code=201)
    def dispense(body: DispenseIn, user: User = Depends(require_role("pharmacist")), s: Session = Depends(rt.session())) -> dict:
        q = item_or_404(s, body.prescription_id)
        if q.status != "verified":
            raise ConflictError("Prescription must be verified before dispensing")
        lines, total = [], 0.0
        for item in q.items:
            drug = s.get(Drug, item["drug_code"])
            if not drug:
                raise ValidationError(f"Unknown drug {item['drug_code']}")
            units = units_needed(item, drug)
            if drug.stock < units:
                raise ConflictError(f"Insufficient stock for {drug.code}")
            drug.stock -= units
            s.add(StockMovement(drug_code=drug.code, delta=-units, reason="dispense", reference=q.prescription_id))
            price = round(units * drug.unit_price, 2)
            total += price
            lines.append({"drug_code": drug.code, "units": units, "unit_price": drug.unit_price, "amount": price})
            if drug.stock <= drug.reorder_level:
                M.pharmacy_stock_low.add(1, {"category": drug.category})
                publish_event(s, db, "StockBelowReorderLevel", {"drug_id": drug.code, "level": drug.stock,
                                                                "reorder_level": drug.reorder_level, "category": drug.category})
        q.status = "dispensed"
        s.add(Dispense(prescription_id=q.prescription_id, items=lines, total_price=round(total, 2), dispensed_by=user.sub))
        publish_event(s, db, "MedicationDispensed", {"prescription_id": q.prescription_id, "patient_id": q.patient_id,
                                                     "items": lines, "total": round(total, 2)}, patient_id=q.patient_id)
        audit(s, db, user, "write", "dispense", q.prescription_id, patient_id=q.patient_id)
        return {"prescription_id": q.prescription_id, "items": lines, "total": round(total, 2)}

    @r.get("/stock")
    def stock(low_only: bool = False, user: User = Depends(require_role("pharmacist", "administrator", "system")),
              s: Session = Depends(rt.session())) -> list[dict]:
        rows = [drug_dict(d) for d in s.execute(select(Drug).order_by(Drug.code)).scalars()]
        return [d for d in rows if d["low"]] if low_only else rows

    @r.get("/drugs/{code}")
    def drug(code: str, user: User = Depends(require_role("pharmacist", "doctor", "system")), s: Session = Depends(rt.session())) -> dict:
        d = s.get(Drug, code.upper())
        if not d:
            raise NotFoundError("Unknown drug")
        return drug_dict(d)

    @r.post("/stock/{code}/receive")
    def receive(code: str, body: ReceiveIn, user: User = Depends(require_role("pharmacist")), s: Session = Depends(rt.session())) -> dict:
        d = s.get(Drug, code.upper())
        if not d:
            raise NotFoundError("Unknown drug")
        d.stock += body.quantity
        s.add(StockMovement(drug_code=d.code, delta=body.quantity, reason="receive"))
        return drug_dict(d)

    return r


def register_handlers(rt: ServiceRuntime) -> None:
    @rt.consumer.on("PrescriptionIssued", "emr-events")
    def _issued(s: Session, env):
        d = env.data
        if not s.get(QueueItem, d["prescription_id"]):
            s.add(QueueItem(prescription_id=d["prescription_id"], patient_id=d["patient_id"], items=d["items"], status="pending"))
