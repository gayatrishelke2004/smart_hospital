"""Load test: appointment search, booking and check-in (Phase 17 step 2; section 10.1: 200 users, 10 min).

    locust -f tests/load/locustfile.py --host http://localhost:8080 --headless -u 200 -r 20 -t 10m --csv tests/reports/load

Compare p95 of 'POST /appointment/v1/appointments' with the SLO (800 ms) on dashboard SH 1/2.
409 responses (slot already taken) are expected under contention and are not failures.
"""
import os
import random
import threading
from datetime import date, timedelta

from locust import HttpUser, between, task

PASSWORD = os.environ.get("SEED_USER_PASSWORD", "Synthetic#2026")
DEPTS = ["general_medicine", "dermatology", "cardiology", "orthopaedics", "paediatrics", "ent"]
_TOKEN: dict[str, str] = {}
_LOCK = threading.Lock()
# All virtual users share one login: the gateway limits logins per IP (10/min) by design.
# Per-user request limits also apply (GATEWAY_RATE_PER_MIN / APIM rate-limit-by-key): raise them for load tests.


class Receptionist(HttpUser):
    wait_time = between(0.5, 2)

    def on_start(self):
        with _LOCK:
            if "t" not in _TOKEN:
                r = self.client.post("/identity/v1/auth/login", json={"username": "reception1", "password": PASSWORD})
                _TOKEN["t"] = r.json()["access_token"]
        self.h = {"authorization": f"Bearer {_TOKEN['t']}"}
        self.patients = ["P-000001", "P-000002"]

    @task(5)
    def search(self):
        day = (date.today() + timedelta(days=random.randint(1, 6))).isoformat()
        self.client.get("/appointment/v1/appointments/slots", params={"date": day, "department": random.choice(DEPTS)},
                        headers=self.h, name="GET /appointment/v1/appointments/slots")

    @task(2)
    def book_and_checkin(self):
        day = (date.today() + timedelta(days=random.randint(1, 6))).isoformat()
        r = self.client.get("/appointment/v1/appointments/slots", params={"date": day, "department": random.choice(DEPTS)},
                            headers=self.h, name="GET /appointment/v1/appointments/slots")
        slots = r.json() if r.status_code == 200 else []
        if not slots:
            return
        with self.client.post("/appointment/v1/appointments", json={"slot_id": random.choice(slots[:5])["slot_id"],
                                                                    "patient_id": random.choice(self.patients), "channel": "reception"},
                              headers=self.h, name="POST /appointment/v1/appointments", catch_response=True) as b:
            if b.status_code == 409:
                b.success()  # contention: correct behaviour
                return
        if b.status_code == 201 and random.random() < 0.3:
            self.client.post(f"/appointment/v1/appointments/{b.json()['appointment_id']}/checkin", headers=self.h,
                             name="POST /appointment/v1/appointments/{id}/checkin")
