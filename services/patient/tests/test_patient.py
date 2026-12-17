from .conftest import bearer, published

NEW = {"first_name": "Meera", "last_name": "Nair", "date_of_birth": "1990-01-15", "sex": "female",
       "phone": "+919811111111", "email": "meera@example.com",
       "consents": [{"kind": "treatment", "granted": True}, {"kind": "reminders", "granted": True}]}


def test_register_publishes_event_and_rejects_duplicate(client, bus):
    r = client.post("/v1/patients", json=NEW, headers=bearer("receptionist"))
    assert r.status_code == 201
    pid = r.json()["patient_id"]
    client.rt.relay.relay_once()
    ev = published(bus, "PatientRegistered")
    assert ev and ev[0]["data"]["patient_id"] == pid
    assert "Meera" not in str(ev[0])  # no names in events
    dup = client.post("/v1/patients", json=NEW, headers=bearer("receptionist"))
    assert dup.status_code == 409


def test_patient_scope_enforced(client):
    own = client.get("/v1/patients/P-000001", headers=bearer("patient", patient_id="P-000001"))
    assert own.status_code == 200
    other = client.get("/v1/patients/P-000002", headers=bearer("patient", patient_id="P-000001"))
    assert other.status_code == 403  # T2


def test_minimal_view_for_pharmacist(client):
    r = client.get("/v1/patients/P-000001", headers=bearer("pharmacist")).json()
    assert "phone" not in r


def test_update_contact_audited(client):
    r = client.put("/v1/patients/P-000001", json={"reminder_channel": "email"},
                   headers=bearer("patient", patient_id="P-000001"))
    assert r.status_code == 200 and r.json()["reminder_channel"] == "email"
    from sqlalchemy import select
    with client.rt.db.session() as s:
        rows = s.execute(select(client.rt.db.infra.audit_log)).mappings().all()
    assert any(a["resource_type"] == "patient_contact" and a["action"] == "write" for a in rows)


def test_validation_error_format(client):
    r = client.post("/v1/patients", json={**NEW, "phone": "abc"}, headers=bearer("receptionist"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert "abc" not in r.text
