import pytest
from fastapi.testclient import TestClient

from zimrecon.api import app, sessions
from zimrecon.feeds import FEEDS

KEYS = {role: f"test-{role}-key-000000" for role in ("viewer", "analyst", "operator")}


def auth(role):
    return {"X-API-Key": KEYS[role]}


@pytest.fixture
def client(db, monkeypatch):
    monkeypatch.setenv("ZIMRECON_API_KEYS", ",".join(f"{k}:{r}-user:{r}" for r, k in KEYS.items()))
    app.dependency_overrides[sessions] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.clear()


def upload(client, role="operator", source="zipit"):
    body = ",".join(FEEDS["zipit"].header) + "\nZ1,REF1,P2P,10.00,USD,2026-11-02T10:00:00+02:00,ZRACC1,BR001,00,\n"
    return client.post("/batches", headers=auth(role), data={"source": source},
                       files={"file": ("zipit_20261102.csv", body.encode(), "text/csv")})


def test_authentication_and_roles(client):
    assert client.get("/health").status_code == 200 and client.get("/ready").status_code == 200
    assert client.get("/summary").status_code == 401
    assert client.get("/summary", headers={"X-API-Key": "wrong"}).status_code == 401
    assert upload(client, "viewer").status_code == 403
    assert client.post("/exceptions/1/actions", headers=auth("viewer"), json={"action": "investigate"}
                       ).status_code == 403
    assert client.post("/runs", headers=auth("analyst"), json={"as_of": "2026-11-03"}).status_code == 403


def test_flow_validation_and_exports(client):
    assert upload(client).status_code == 201
    assert upload(client).status_code == 200
    assert upload(client, source="nope").status_code == 422
    run = client.post("/runs", headers=auth("operator"), json={"as_of": "2026-11-30"})
    assert run.status_code == 201 and run.json()["actor"] == "operator-user"
    cases = client.get("/exceptions", headers=auth("viewer"),
                       params={"source": "zipit", "search": "Z1", "run_id": run.json()["id"]}).json()
    assert [c["category"] for c in cases] == ["PENDING_COUNTERPART"]
    assert client.get("/exceptions", headers=auth("viewer"), params={"source": "card"}).json() == []
    detail = client.get(f"/exceptions/{cases[0]['id']}", headers=auth("viewer")).json()
    assert detail["raw_records"][0]["payload"]["zipit_id"] == "Z1"
    url = f"/exceptions/{cases[0]['id']}/actions"
    assert client.post(url, headers=auth("analyst"), json={"action": "resolve"}).status_code == 409
    assert client.post(url, headers=auth("analyst"), json={"action": "delete"}).status_code == 422
    assert client.post("/exceptions/999/actions", headers=auth("analyst"),
                       json={"action": "investigate"}).status_code == 404
    assert client.get("/exceptions?limit=1000", headers=auth("viewer")).status_code == 422
    assert client.get("/runs/missing", headers=auth("viewer")).status_code == 404
    for name in ("exceptions", "matches", "rejected", "settlements", "breakdown", "runs"):
        assert client.get(f"/reports/{name}.csv", headers=auth("viewer")).status_code == 200
    assert client.get("/audit", headers=auth("viewer")).json()
    assert cases[0]["amount"] == "10.00"  # money is a string, never a JSON float
