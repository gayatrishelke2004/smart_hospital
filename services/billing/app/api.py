"""Billing and Insurance service (BIL-1, BIL-2): charges collected from events, itemised
invoices that reconcile, payments, claim pre-check, and a mock insurer."""
from __future__ import annotations

import math
import re
import uuid
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from shcommon.app_factory import ServiceRuntime
from shcommon.audit import audit
from shcommon.auth import User, ensure_patient_scope, require_role
from shcommon.errors import ConflictError, NotFoundError, ValidationError
from shcommon.outbox import publish_event
from shcommon.telemetry import M
from sqlalchemy import select
from sqlalchemy.orm import Session

from .documents import load_document, make_pdf, store_document
from .models import Charge, Claim, Invoice, Payment, Stay, Tariff

PHARMACY_TAX = 0.12  # synthetic rule: medicines taxed, clinical services exempt
TARIFFS = [
    ("REG", "Registration", 200.0, "registration"),
    ("CONS", "Outpatient consultation", 800.0, "consultation"),
    ("CONS_IPD", "Inpatient doctor visit", 1000.0, "consultation"),
    ("PROC_MINOR", "Minor procedure", 2500.0, "procedure"),
    ("BED_GENERAL", "General ward bed (per day)", 2000.0, "bed"),
    ("BED_ICU", "ICU bed (per day)", 9000.0, "bed"),
    ("LAB_HB", "Haemoglobin", 150.0, "lab"), ("LAB_WBC", "White cell count", 150.0, "lab"),
    ("LAB_PLT", "Platelets", 150.0, "lab"), ("LAB_GLU_F", "Fasting glucose", 120.0, "lab"),
    ("LAB_NA", "Sodium", 180.0, "lab"), ("LAB_K", "Potassium", 180.0, "lab"),
    ("LAB_CREAT", "Creatinine", 200.0, "lab"), ("LAB_TROP", "Troponin I", 1200.0, "lab"),
    ("LAB_CRP", "C-reactive protein", 450.0, "lab"),
]
SERVICE_CODES = {"consultation": "CONS", "procedure": "PROC_MINOR", "inpatient_visit": "CONS_IPD"}
MOCK_POLICY_LIMIT = 150000.0
ICD = re.compile(r"^[A-Z][0-9]{2}(\.[0-9A-Z]{1,4})?$")


def seed(s: Session) -> None:
    for code, desc, amt, kind in TARIFFS:
        if not s.get(Tariff, code):
            s.add(Tariff(code=code, description=desc, amount=amt, kind=kind))


def add_charge(s: Session, source: str, patient_id: str, kind: str, code: str, description: str, qty: float,
               unit: float, tax_rate: float = 0.0, encounter_id: str | None = None, admission_id: str | None = None) -> None:
    if s.execute(select(Charge.id).where(Charge.source == source)).first():
        return  # idempotent capture
    s.add(Charge(patient_id=patient_id, source=source, kind=kind, code=code, description=description, quantity=qty,
                 unit_amount=unit, amount=round(qty * unit, 2), tax_rate=tax_rate, encounter_id=encounter_id,
                 admission_id=admission_id, status="open"))


def charge_from_tariff(s: Session, source: str, patient_id: str, code: str, qty: float = 1, **kw) -> None:
    t = s.get(Tariff, code)
    if t:
        add_charge(s, source, patient_id, t.kind, t.code, t.description, qty, t.amount, **kw)


class InvoiceIn(BaseModel):
    patient_id: str
    type: str = Field(pattern="^(opd|ipd)$")
    admission_id: str | None = None


class PaymentIn(BaseModel):
    amount: float = Field(gt=0)
    method: str = Field(pattern="^(cash|card|upi|insurance)$")


class PrecheckIn(BaseModel):
    invoice_id: str
    insurer: str = "MockInsure"
    documents: list[str] = Field(default_factory=list)  # e.g. id_proof, policy_card, discharge_summary, lab_reports
    diagnosis_codes: list[str] = Field(default_factory=list)


def lines_of(s: Session, invoice_id: str) -> list[dict]:
    return [{"code": c.code, "description": c.description, "kind": c.kind, "quantity": c.quantity, "unit_amount": c.unit_amount,
             "amount": c.amount, "tax": round(c.amount * c.tax_rate, 2), "source": f"charge:{c.id}"}
            for c in s.execute(select(Charge).where(Charge.invoice_id == invoice_id).order_by(Charge.id)).scalars()]


def invoice_dict(s: Session, inv: Invoice) -> dict:
    return {"invoice_id": inv.id, "patient_id": inv.patient_id, "type": inv.type, "admission_id": inv.admission_id,
            "subtotal": inv.subtotal, "tax": inv.tax, "total": inv.total, "paid": inv.paid,
            "balance": round(inv.total - inv.paid, 2), "status": inv.status, "lines": lines_of(s, inv.id),
            "created_at": inv.created_at.isoformat()}


def precheck_findings(s: Session, inv: Invoice, body: PrecheckIn) -> list[dict]:
    """Deterministic claim rules (synthetic). The Billing Agent explains these; it does not decide them."""
    findings: list[dict] = []
    kinds = {ln["kind"] for ln in lines_of(s, inv.id)}
    required = {"id_proof", "policy_card", "itemised_invoice"}
    if inv.type == "ipd":
        required |= {"discharge_summary", "admission_note"}
    if "lab" in kinds:
        required.add("lab_reports")
    if "pharmacy" in kinds:
        required.add("prescription_copy")
    provided = set(body.documents) | {"itemised_invoice"}
    for doc in sorted(required - provided):
        findings.append({"type": "missing_document", "item": doc, "severity": "blocking", "rule": "TARIFF-DOC-01"})
    if not body.diagnosis_codes:
        findings.append({"type": "coding", "item": "diagnosis_code", "severity": "blocking", "rule": "CODING-01",
                         "message": "At least one ICD-10 diagnosis code is required"})
    for code in body.diagnosis_codes:
        if not ICD.match(code):
            findings.append({"type": "coding", "item": code, "severity": "blocking", "rule": "CODING-02",
                             "message": "Diagnosis code is not in ICD-10 format"})
    if inv.total > MOCK_POLICY_LIMIT:
        findings.append({"type": "limit", "item": "total", "severity": "warning", "rule": "POLICY-LIMIT-01",
                         "message": f"Total exceeds the mock policy limit of {MOCK_POLICY_LIMIT:.0f}"})
    if s.execute(select(Claim.id).where(Claim.invoice_id == inv.id, Claim.status.in_(("submitted", "accepted")))).first():
        findings.append({"type": "duplicate", "item": inv.id, "severity": "blocking", "rule": "DUP-01",
                         "message": "A claim for this invoice was already submitted"})
    return findings


def build_router(rt: ServiceRuntime) -> APIRouter:
    r = APIRouter(prefix="/v1", tags=["billing"])
    db = rt.db

    def inv_or_404(s: Session, iid: str) -> Invoice:
        inv = s.get(Invoice, iid)
        if not inv:
            raise NotFoundError("Invoice not found")
        return inv

    @r.get("/charges")
    def charges(patient_id: str, status: str = "open", user: User = Depends(require_role("billing_officer", "system")),
                s: Session = Depends(rt.session())) -> list[dict]:
        q = select(Charge).where(Charge.patient_id == patient_id, Charge.status == status).order_by(Charge.id)
        return [{"charge_id": c.id, "code": c.code, "description": c.description, "kind": c.kind, "amount": c.amount,
                 "admission_id": c.admission_id} for c in s.execute(q).scalars()]

    @r.post("/invoices", status_code=201)
    def create_invoice(body: InvoiceIn, user: User = Depends(require_role("billing_officer", "system")),
                       s: Session = Depends(rt.session())) -> dict:
        q = select(Charge).where(Charge.patient_id == body.patient_id, Charge.status == "open")
        if body.type == "ipd":
            if not body.admission_id:
                raise ValidationError("admission_id is required for an IPD invoice")
            q = q.where(Charge.admission_id == body.admission_id)
        else:
            q = q.where(Charge.admission_id.is_(None))
        chs = s.execute(q.order_by(Charge.id)).scalars().all()
        if not chs:
            raise ConflictError("No open charges to invoice")
        inv = Invoice(id="INV-" + uuid.uuid4().hex[:8].upper(), patient_id=body.patient_id, type=body.type,
                      admission_id=body.admission_id, subtotal=0, tax=0, total=0, status="issued")
        subtotal = round(sum(c.amount for c in chs), 2)
        tax = round(sum(round(c.amount * c.tax_rate, 2) for c in chs), 2)
        inv.subtotal, inv.tax, inv.total = subtotal, tax, round(subtotal + tax, 2)
        s.add(inv)
        for c in chs:
            c.invoice_id, c.status = inv.id, "invoiced"
        s.flush()
        # reconciliation guard: line amounts must add up exactly
        if abs(sum(ln["amount"] for ln in lines_of(s, inv.id)) - inv.subtotal) >= 0.01:
            raise ConflictError("Invoice lines do not reconcile with the subtotal")
        pdf_lines = [f"CityCare Multi-Specialty Hospital (fictional) - Invoice {inv.id}", f"Patient: {inv.patient_id}   Type: {inv.type.upper()}",
                     "-" * 70] + [f"{ln['code']:<12}{ln['description'][:34]:<36}{ln['quantity']:>5.0f}{ln['amount']:>12.2f}" for ln in lines_of(s, inv.id)] + \
                    ["-" * 70, f"{'Subtotal':<53}{inv.subtotal:>12.2f}", f"{'Tax':<53}{inv.tax:>12.2f}", f"{'Total':<53}{inv.total:>12.2f}",
                     "", "Synthetic training data. Not a real invoice."]
        inv.document_ref = store_document(f"{inv.id}.pdf", make_pdf(pdf_lines))
        publish_event(s, db, "InvoiceGenerated", {"invoice_id": inv.id, "patient_id": inv.patient_id, "amount": inv.total,
                                                  "type": inv.type, "admission_id": inv.admission_id}, patient_id=inv.patient_id)
        M.invoices_generated.add(1, {"type": inv.type})
        audit(s, db, user, "write", "invoice", inv.id, patient_id=inv.patient_id)
        return invoice_dict(s, inv)

    @r.get("/invoices/{iid}")
    def get_invoice(iid: str, request: Request, user: User = Depends(require_role("billing_officer", "patient", "system")),
                    s: Session = Depends(rt.session())) -> dict:
        inv = inv_or_404(s, iid)
        ensure_patient_scope(user, inv.patient_id, request)
        audit(s, db, user, "read", "invoice", iid, patient_id=inv.patient_id)
        return invoice_dict(s, inv)

    @r.get("/invoices/{iid}/pdf")
    def invoice_pdf(iid: str, request: Request, user: User = Depends(require_role("billing_officer", "patient")),
                    s: Session = Depends(rt.session())) -> Response:
        inv = inv_or_404(s, iid)
        ensure_patient_scope(user, inv.patient_id, request)
        return Response(load_document(inv.document_ref), media_type="application/pdf")

    @r.get("/invoices")
    def list_invoices(patient_id: str, request: Request, user: User = Depends(require_role("billing_officer", "patient", "system")),
                      s: Session = Depends(rt.session())) -> list[dict]:
        ensure_patient_scope(user, patient_id, request)
        return [{"invoice_id": i.id, "type": i.type, "total": i.total, "status": i.status}
                for i in s.execute(select(Invoice).where(Invoice.patient_id == patient_id)).scalars()]

    @r.post("/invoices/{iid}/payments", status_code=201)
    def pay(iid: str, body: PaymentIn, user: User = Depends(require_role("billing_officer")), s: Session = Depends(rt.session())) -> dict:
        inv = inv_or_404(s, iid)
        if body.amount > round(inv.total - inv.paid, 2) + 0.001:
            raise ValidationError("Payment exceeds the balance")
        s.add(Payment(invoice_id=iid, amount=body.amount, method=body.method))
        inv.paid = round(inv.paid + body.amount, 2)
        inv.status = "paid" if math.isclose(inv.paid, inv.total, abs_tol=0.005) else "partially_paid"
        publish_event(s, db, "PaymentReceived", {"invoice_id": iid, "patient_id": inv.patient_id, "amount": body.amount,
                                                 "method": body.method}, patient_id=inv.patient_id)
        audit(s, db, user, "write", "payment", iid, patient_id=inv.patient_id)
        return invoice_dict(s, inv)

    @r.post("/claims/precheck", status_code=201)
    def precheck(body: PrecheckIn, user: User = Depends(require_role("billing_officer", "system")), s: Session = Depends(rt.session())) -> dict:
        inv = inv_or_404(s, body.invoice_id)
        findings = precheck_findings(s, inv, body)
        claim = Claim(id="CLM-" + uuid.uuid4().hex[:8].upper(), invoice_id=inv.id, insurer=body.insurer, status="prechecked",
                      findings=findings, documents=body.documents, diagnosis_codes=body.diagnosis_codes)
        s.add(claim)
        audit(s, db, user, "write", "claim_precheck", claim.id, patient_id=inv.patient_id)
        return {"claim_id": claim.id, "invoice_id": inv.id, "ready": not any(f["severity"] == "blocking" for f in findings),
                "findings": findings}

    @r.post("/claims/{cid}/submit")
    def submit(cid: str, user: User = Depends(require_role("billing_officer")), s: Session = Depends(rt.session())) -> dict:
        """L2: a billing officer approves the submission (the agent never submits)."""
        c = s.get(Claim, cid)
        if not c:
            raise NotFoundError("Claim not found")
        if c.status != "prechecked":
            raise ConflictError(f"Claim is {c.status}")
        if any(f["severity"] == "blocking" for f in c.findings):
            raise ValidationError("Resolve blocking findings and re-run the pre-check before submitting")
        inv = inv_or_404(s, c.invoice_id)
        decision = mock_insurer_decision(inv.total, c.diagnosis_codes)
        c.status, c.submitted_by, c.insurer_reference = decision["status"], user.sub, decision["reference"]
        audit(s, db, user, "approve", "claim", cid, patient_id=inv.patient_id, purpose="claim_submission")
        return {"claim_id": cid, **decision}

    @r.post("/mock-insurer/claims")
    def mock_insurer(payload: dict, user: User = Depends(require_role("system", "billing_officer"))) -> dict:
        return mock_insurer_decision(float(payload.get("amount", 0)), payload.get("diagnosis_codes", []))

    @r.get("/billing-summary")
    def summary(day: date = Query(alias="date"), user: User = Depends(require_role("administrator", "system")),
                s: Session = Depends(rt.session())) -> dict:
        lo, hi = datetime.combine(day, time.min), datetime.combine(day + timedelta(days=1), time.min)
        invs = s.execute(select(Invoice).where(Invoice.created_at >= lo, Invoice.created_at < hi)).scalars().all()
        return {"date": day.isoformat(), "invoices": len(invs), "billed": round(sum(i.total for i in invs), 2),
                "collected": round(sum(i.paid for i in invs), 2), "source": "billing-service /v1/billing-summary"}

    return r


def mock_insurer_decision(amount: float, codes: list[str]) -> dict:
    ok = amount <= MOCK_POLICY_LIMIT and bool(codes)
    return {"status": "accepted" if ok else "rejected", "reference": "MI-" + uuid.uuid4().hex[:6].upper(),
            "approved_amount": round(min(amount, MOCK_POLICY_LIMIT), 2) if ok else 0.0}


def register_handlers(rt: ServiceRuntime) -> None:
    c = rt.consumer

    def admission_for(s: Session, patient_id: str) -> str | None:
        st = s.execute(select(Stay).where(Stay.patient_id == patient_id, Stay.discharged_at.is_(None))).scalar_one_or_none()
        return st.admission_id if st else None

    @c.on("PatientRegistered", "patient-events")
    def _registered(s, env):
        charge_from_tariff(s, f"{env.event_id}:REG", env.data["patient_id"], "REG")

    @c.on("EncounterClosed", "emr-events")
    def _closed(s, env):
        d = env.data
        adm = d.get("admission_id") or admission_for(s, d["patient_id"])
        for i, svc in enumerate(d.get("services", ["consultation"])):
            code = SERVICE_CODES.get(svc, "CONS")
            if adm and code == "CONS":
                code = "CONS_IPD"
            charge_from_tariff(s, f"{env.event_id}:{i}", d["patient_id"], code, encounter_id=d["encounter_id"], admission_id=adm)

    @c.on("LabResultReady", "lab-events")
    def _lab(s, env):
        d = env.data
        adm = admission_for(s, d["patient_id"])
        for test in d.get("tests", []):
            charge_from_tariff(s, f"{env.event_id}:{test}", d["patient_id"], f"LAB_{test}", encounter_id=d.get("encounter_id"),
                               admission_id=adm)

    @c.on("MedicationDispensed", "pharmacy-events")
    def _meds(s, env):
        d = env.data
        adm = admission_for(s, d["patient_id"])
        for ln in d["items"]:
            add_charge(s, f"{env.event_id}:{ln['drug_code']}", d["patient_id"], "pharmacy", ln["drug_code"],
                       f"Medicine {ln['drug_code']}", ln["units"], ln["unit_price"], tax_rate=PHARMACY_TAX, admission_id=adm)

    @c.on("PatientAdmitted", "bed-events")
    def _admitted(s, env):
        d = env.data
        if not s.get(Stay, d["admission_id"]):
            rate_code = "BED_ICU" if d.get("ward_type") == "icu" else "BED_GENERAL"
            s.add(Stay(admission_id=d["admission_id"], patient_id=d["patient_id"], ward=d.get("ward"),
                       daily_rate=s.get(Tariff, rate_code).amount, admitted_at=datetime.fromisoformat(d["admitted_at"])))

    @c.on("PatientDischarged", "bed-events")
    def _discharged(s, env):
        d = env.data
        st = s.get(Stay, d["admission_id"])
        if not st:
            raise ValueError("Unknown admission")  # poison: discharge before admission
        st.discharged_at = datetime.fromisoformat(d["discharged_at"])
        days = max(1, math.ceil((st.discharged_at - st.admitted_at).total_seconds() / 86400))
        code = "BED_ICU" if st.daily_rate >= 9000 else "BED_GENERAL"
        add_charge(s, f"{env.event_id}:BED", st.patient_id, "bed", code, f"Bed charges ({st.ward})", days, st.daily_rate,
                   admission_id=st.admission_id)

    @c.on("AdmissionCancelled", "bed-events")
    def _cancelled(s, env):
        """Saga compensation: void open charges of a cancelled admission."""
        for ch in s.execute(select(Charge).where(Charge.admission_id == env.data["admission_id"], Charge.status == "open")).scalars():
            ch.status = "voided"
        st = s.get(Stay, env.data["admission_id"])
        if st:
            s.delete(st)

