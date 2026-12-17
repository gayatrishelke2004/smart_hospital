from shcommon.auth import decode_token


def login(client, u, p="Synthetic#2026"):
    return client.post("/v1/auth/login", json={"username": u, "password": p})


def test_login_issues_role_token(client):
    r = login(client, "doctor1")
    assert r.status_code == 200
    user = decode_token(r.json()["access_token"])
    assert user.role == "doctor" and user.staff_id == "D-001"


def test_me_requires_token(client):
    assert client.get("/v1/auth/me").status_code == 401
    tok = login(client, "patient1").json()["access_token"]
    me = client.get("/v1/auth/me", headers={"authorization": f"Bearer {tok}"}).json()
    assert me["role"] == "patient" and me["patient_id"] == "P-000001"


def test_bad_password_is_audited_and_locks(client):
    for _ in range(5):
        assert login(client, "nurse1", "wrong-pass").status_code == 401
    assert login(client, "nurse1").status_code == 401  # locked
    from sqlalchemy import func, select
    with client.rt.db.session() as s:
        n = s.execute(select(func.count()).select_from(client.rt.db.infra.audit_log)).scalar_one()
    assert n >= 6


def test_roles_forbidden_for_patient(client):
    tok = login(client, "patient1").json()["access_token"]
    r = client.get("/v1/roles", headers={"authorization": f"Bearer {tok}"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "AUTH_FORBIDDEN"
