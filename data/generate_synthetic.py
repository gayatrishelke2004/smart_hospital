#!/usr/bin/env python3
"""Synthetic data plan (Phase 1 step 5): fictional patients and activity, fixed seed.

    python data/generate_synthetic.py --dry-run                    # write data/synthetic/*.json only
    python data/generate_synthetic.py --gateway http://localhost:8080 --patients 50 --bookings 120

Through the gateway it: registers patients (receptionist), creates their portal accounts,
books appointments (portal/reception channels), checks some in and marks some no-show.
Doctors, departments, slots, drugs, lab tests and reference ranges are seeded by the services.
Never use real patient data.
"""
from __future__ import annotations

import argparse
import json
import random
from datetime import date, timedelta
from pathlib import Path

from faker import Faker

SEED = 2026
fake = Faker("en_IN")
Faker.seed(SEED)
R = random.Random(SEED)
DEPTS = ["general_medicine", "dermatology", "cardiology", "orthopaedics", "paediatrics", "ent"]


def make_patients(n: int) -> list[dict]:
    out = []
    for _ in range(n):
        sex = R.choice(["female", "male"])
        out.append({"first_name": fake.first_name_female() if sex == "female" else fake.first_name_male(), "last_name": fake.last_name(),
                    "date_of_birth": fake.date_of_birth(minimum_age=1, maximum_age=90).isoformat(), "sex": sex,
                    "phone": "+9198" + "".join(R.choice("0123456789") for _ in range(8)), "email": None,
                    "address": fake.city(), "reminder_channel": R.choice(["sms", "email"]),
                    "consents": [{"kind": k, "granted": True} for k in ("treatment", "data_processing", "reminders")] +
                                [{"kind": "ai_assistance", "granted": R.random() < 0.8}]})
    for p in out:
        p["email"] = f"{p['first_name'].lower()}.{p['last_name'].lower()}.{R.randint(1, 999)}@example.com"
    return out


def run(gateway: str, n_patients: int, n_bookings: int, password: str) -> None:
    import httpx

    c = httpx.Client(base_url=gateway, timeout=30)

    def login(u: str) -> dict:
        r = c.post("/identity/v1/auth/login", json={"username": u, "password": password})
        r.raise_for_status()
        return {"authorization": f"Bearer {r.json()['access_token']}"}

    rec = login("reception1")
    patients = make_patients(n_patients)
    ids = []
    for p in patients:
        r = c.post("/patient/v1/patients", json=p, headers=rec)
        if r.status_code == 201:
            pid = r.json()["patient_id"]
            ids.append(pid)
            c.post("/identity/v1/users", json={"username": f"pt-{pid.lower()}", "password": password, "role": "patient", "patient_id": pid},
                   headers=rec)
    print(f"registered {len(ids)} patients")
    booked = 0
    for _ in range(n_bookings):
        day = date.today() + timedelta(days=R.randint(1, 10))
        dept = R.choice(DEPTS)
        slots = c.get("/appointment/v1/appointments/slots", params={"date": day.isoformat(), "department": dept}, headers=rec).json()
        if not isinstance(slots, list) or not slots:
            continue
        r = c.post("/appointment/v1/appointments", json={"slot_id": R.choice(slots)["slot_id"], "patient_id": R.choice(ids), "channel": "reception"},
                   headers=rec)
        booked += r.status_code == 201
    print(f"booked {booked} appointments")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gateway", default="http://localhost:8080")
    ap.add_argument("--patients", type=int, default=50)
    ap.add_argument("--bookings", type=int, default=120)
    ap.add_argument("--password", default="Synthetic#2026")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.dry_run:
        out = Path(__file__).parent / "synthetic"
        out.mkdir(exist_ok=True)
        (out / "patients.json").write_text(json.dumps(make_patients(a.patients), indent=2))
        print(f"wrote {out / 'patients.json'}")
        return
    run(a.gateway, a.patients, a.bookings, a.password)


if __name__ == "__main__":
    main()
