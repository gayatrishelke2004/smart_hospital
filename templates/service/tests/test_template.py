from .conftest import bearer


def test_health_and_ready(client):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/ready").json()["status"] == "ready"


def test_create_requires_role(client):
    assert client.post("/v1/items", json={"label": "x"}).status_code == 401
    assert client.post("/v1/items", json={"label": "x"}, headers=bearer("patient", patient_id="P-1")).status_code == 403
    r = client.post("/v1/items", json={"label": "x"}, headers=bearer("administrator"))
    assert r.status_code == 201 and r.headers["x-correlation-id"]
