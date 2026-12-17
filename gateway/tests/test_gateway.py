import os

os.environ["SH_SKIP_MODULE_APP"] = "1"

import httpx  # noqa: E402
from app.main import create_app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from shcommon.testing import bearer  # noqa: E402


def echo(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"host": request.url.host, "path": request.url.path,
                                     "cid": request.headers.get("x-correlation-id")})


def client():
    return TestClient(create_app(httpx.MockTransport(echo)))


def test_routes_by_prefix_and_strips_it():
    r = client().get("/appointment/v1/appointments", headers={**bearer("patient", patient_id="P-1"), "x-correlation-id": "c-test"})
    assert r.json() == {"host": "appointment-service", "path": "/v1/appointments", "cid": "c-test"}


def test_login_is_public_everything_else_needs_token():
    c = client()
    assert c.post("/identity/v1/auth/login", json={}).status_code == 200
    assert c.get("/patient/v1/patients/P-1").status_code == 401
    assert c.get("/patient/v1/patients/P-1", headers={"authorization": "Bearer forged.token.here"}).status_code == 401


def test_rate_limit_and_body_limit(monkeypatch):
    import app.main as gw
    monkeypatch.setattr(gw, "RATE_PER_MIN", 3)
    c = client()
    h = bearer("doctor", sub="rate-test")
    codes = [c.get("/emr/v1/encounters?patient_id=P-1", headers=h).status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and codes[-1] == 429
    big = c.post("/emr/v1/x", content=b"x" * (300 * 1024), headers=bearer("doctor", sub="other"))
    assert big.status_code == 413
