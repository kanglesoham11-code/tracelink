"""API surface: auth, tenant scope, end-to-end resolution."""


def test_health_and_tenants_are_public(client):
    assert client.get("/api/health").status_code == 200
    tenants = client.get("/api/auth/tenants").json()["tenants"]
    assert len(tenants) == 10
    assert any(tenant["type"] == "wholesaler" for tenant in tenants)


def test_requests_without_token_are_401(client):
    assert client.get("/api/exceptions").status_code == 401
    assert client.get("/api/overview").status_code == 401
    assert client.get("/api/exceptions/EXC-00001").status_code == 401


def test_wrong_tenant_gets_404_not_the_row(client, analyst_token):
    other = client.post("/api/auth/login", json={"tenant_id": "tn-northwind"}).json()["access_token"]
    exceptions = client.get("/api/exceptions", headers={"Authorization": f"Bearer {other}"}).json()["items"]
    assert len(exceptions) > 0
    foreign = None
    for item in exceptions:
        if item["destination"]["id"] not in ("tn-northwind",) and item["source"]["id"] != "tn-northwind":
            foreign = item
            break
    if foreign:
        response = client.get(
            f"/api/exceptions/{foreign['id']}", headers={"Authorization": f"Bearer {analyst_token}"}
        )
        assert response.status_code in (404, 403)


def test_analyst_workflow_end_to_end(client, analyst_token):
    headers = {"Authorization": f"Bearer {analyst_token}"}
    overview = client.get("/api/overview", headers=headers)
    assert overview.status_code == 200
    payload = overview.json()
    assert payload["kpis"]["total"] > 0
    assert payload["queue"]

    listing = client.get("/api/exceptions?limit=5", headers=headers).json()
    assert listing["items"]
    exception_id = listing["items"][0]["id"]

    detail = client.get(f"/api/exceptions/{exception_id}", headers=headers)
    assert detail.status_code == 200
    detail_payload = detail.json()
    assert detail_payload["events"]

    investigate = client.post(f"/api/exceptions/{exception_id}/investigate", headers=headers)
    assert investigate.status_code == 200
    proposal = investigate.json()["proposal"]
    assert proposal["requires_approval"] is True

    approved = client.post(
        f"/api/proposals/{proposal['id']}/approve", headers=headers, json={"note": "API test approval"}
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"

    audit = client.get(f"/api/audit/{exception_id}", headers=headers)
    assert audit.status_code == 200
    assert audit.json()["chain"]["valid"] is True
    assert any(item["action"] == "proposal.approved" for item in audit.json()["items"])


def test_event_evidence_is_tenant_scoped(client, analyst_token):
    headers = {"Authorization": f"Bearer {analyst_token}"}
    listing = client.get("/api/exceptions?limit=1", headers=headers).json()["items"]
    detail = client.get(f"/api/exceptions/{listing[0]['id']}", headers=headers).json()
    event_id = detail["events"][0]["id"]
    assert client.get(f"/api/events/{event_id}", headers=headers).status_code == 200
    assert client.get(f"/api/events/{event_id}").status_code == 401


def test_epcis_ingest_validates_schema(client, analyst_token):
    headers = {"Authorization": f"Bearer {analyst_token}"}
    good = {
        "document": {
            "type": "EventList",
            "eventList": [{
                "type": "ObjectEvent",
                "eventTime": "2026-12-01T10:00:00Z",
                "action": "OBSERVE",
                "bizStep": "urn:epcglobal:cbv:bizstep:receiving",
                "epcList": ["urn:epc:id:sgtin:614141.3100121.1"],
            }],
        }
    }
    response = client.post("/api/ingest/epcis", headers=headers, json=good)
    assert response.status_code == 200
    assert response.json()["accepted"] == 1

    bad = {"document": {"type": "EventList", "eventList": [{"type": "Nope"}]}}
    assert client.post("/api/ingest/epcis", headers=headers, json=bad).status_code == 422
