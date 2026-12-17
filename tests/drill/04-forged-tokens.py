#!/usr/bin/env python3
"""Drill 4: 20 requests with expired or forged tokens.
Expected: sh.auth.failures and access.denied logs, suspicious-access alert, NO data returned.
    python tests/drill/04-forged-tokens.py --gateway http://localhost:8080
"""
import argparse
import base64
import json
import time

import httpx


def b64(d: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")


ap = argparse.ArgumentParser()
ap.add_argument("--gateway", default="http://localhost:8080")
a = ap.parse_args()
now = int(time.time())
tokens = []
for i in range(20):
    claims = {"sub": f"attacker-{i}", "role": "administrator", "iss": "smarthospital-identity", "aud": "smarthospital-api",
              "exp": now - 3600 if i % 2 else now + 3600}
    tokens.append(f"{b64({'alg': 'HS256', 'typ': 'JWT'})}.{b64(claims)}.{b64({'sig': i})}")
codes = []
with httpx.Client(base_url=a.gateway, timeout=10) as c:
    for t in tokens:
        r = c.get("/patient/v1/patients/P-000001", headers={"authorization": f"Bearer {t}"})
        codes.append(r.status_code)
        assert "first_name" not in r.text, "DATA LEAK"
print(f"{len(codes)} requests -> status codes {sorted(set(codes))}; no data returned")
