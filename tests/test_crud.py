from __future__ import annotations

from tests.conftest import cond_doc, obs_doc, patient_doc


def test_create_read_roundtrip(api, make):
    p = make(patient_doc())
    assert p["meta"]["versionId"] == "1"
    r = api.client.get(f"/Patient/{p['id']}", headers=api.system())
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/fhir+json")
    assert r.headers["etag"] == 'W/"1"'
    assert "last-modified" in r.headers
    assert r.json()["name"][0]["family"] == "Silva"


def test_unauthenticated_is_401(api):
    r = api.client.get("/Patient/1")
    assert r.status_code == 401
    assert r.json()["resourceType"] == "OperationOutcome"
    assert "Bearer" in r.headers["www-authenticate"]


def test_create_sets_location_and_prefer_minimal(api):
    r = api.client.post(
        "/Patient", json=patient_doc(), headers={**api.system(), "Prefer": "return=minimal"}
    )
    assert r.status_code == 201 and r.content == b""
    assert "/Patient/" in r.headers["location"] and "_history/1" in r.headers["location"]


def test_prefer_operation_outcome_carries_warnings(api, make):
    p = make(patient_doc())
    doc = cond_doc(p["id"], code="999999999")  # unknown SNOMED code -> warning only
    r = api.client.post(
        "/Condition", json=doc, headers={**api.system(), "Prefer": "return=OperationOutcome"}
    )
    assert r.status_code == 201
    assert r.json()["resourceType"] == "OperationOutcome"
    assert any(i["severity"] == "warning" for i in r.json()["issue"])


def test_client_supplied_id_on_post_is_ignored(api):
    r = api.client.post("/Patient", json=patient_doc(id="client-id"), headers=api.system())
    assert r.json()["id"] != "client-id"


def test_update_creates_new_version_and_history(api, make):
    p = make(patient_doc())
    pid = p["id"]
    upd = {**p, "gender": "other"}
    r = api.client.put(f"/Patient/{pid}", json=upd, headers=api.system())
    assert r.status_code == 200 and r.json()["meta"]["versionId"] == "2"
    v1 = api.client.get(f"/Patient/{pid}/_history/1", headers=api.system())
    assert v1.json()["gender"] == "female"
    hist = api.client.get(f"/Patient/{pid}/_history", headers=api.system()).json()
    assert hist["type"] == "history" and hist["total"] == 2
    assert [e["response"]["etag"] for e in hist["entry"]] == ['W/"2"', 'W/"1"']


def test_noop_update_does_not_bump_version(api, make):
    p = make(patient_doc())
    r = api.client.put(f"/Patient/{p['id']}", json=p, headers=api.system())
    assert r.status_code == 200 and r.json()["meta"]["versionId"] == "1"


def test_if_match_optimistic_locking(api, make):
    p = make(patient_doc())
    pid = p["id"]
    ok = api.client.put(
        f"/Patient/{pid}",
        json={**p, "gender": "other"},
        headers={**api.system(), "If-Match": 'W/"1"'},
    )
    assert ok.status_code == 200
    stale = api.client.put(
        f"/Patient/{pid}",
        json={**p, "gender": "male"},
        headers={**api.system(), "If-Match": 'W/"1"'},
    )
    assert stale.status_code == 412
    assert stale.json()["issue"][0]["code"] == "conflict"


def test_if_match_required_when_configured(app, settings):
    from fastapi.testclient import TestClient
    from tests.conftest import Api

    from fhir_ehr.api.app import create_app

    s2 = settings.model_copy(update={"require_if_match": True})
    a = create_app(s2, create_tables=True)
    with TestClient(a):
        api = Api(a, s2)
        p = api.client.post("/Patient", json=patient_doc(), headers=api.system()).json()
        r = api.client.put(
            f"/Patient/{p['id']}", json={**p, "gender": "other"}, headers=api.system()
        )
        assert r.status_code == 428


def test_if_none_match_returns_304(api, make):
    p = make(patient_doc())
    r = api.client.get(f"/Patient/{p['id']}", headers={**api.system(), "If-None-Match": 'W/"1"'})
    assert r.status_code == 304


def test_delete_is_soft_and_history_kept(api, make):
    p = make(patient_doc())
    pid = p["id"]
    assert api.client.delete(f"/Patient/{pid}", headers=api.system()).status_code == 204
    gone = api.client.get(f"/Patient/{pid}", headers=api.system())
    assert gone.status_code == 410
    hist = api.client.get(f"/Patient/{pid}/_history", headers=api.system()).json()
    assert hist["entry"][0]["request"]["method"] == "DELETE"
    assert "resource" not in hist["entry"][0]
    assert api.client.get(f"/Patient/{pid}/_history/1", headers=api.system()).status_code == 200
    # idempotent
    assert api.client.delete(f"/Patient/{pid}", headers=api.system()).status_code == 204


def test_put_after_delete_resurrects_with_new_version(api, make):
    p = make(patient_doc())
    pid = p["id"]
    api.client.delete(f"/Patient/{pid}", headers=api.system())
    r = api.client.put(f"/Patient/{pid}", json={**patient_doc(), "id": pid}, headers=api.system())
    assert r.status_code == 201 and r.json()["meta"]["versionId"] == "3"


def test_update_as_create_with_client_id(api):
    r = api.client.put(
        "/Patient/my-id-1", json={**patient_doc(), "id": "my-id-1"}, headers=api.system()
    )
    assert r.status_code == 201
    assert api.client.get("/Patient/my-id-1", headers=api.system()).status_code == 200


def test_update_id_mismatch_and_bad_id(api):
    r = api.client.put("/Patient/a", json={**patient_doc(), "id": "b"}, headers=api.system())
    assert r.status_code == 400
    r = api.client.put("/Patient/bad id!", json=patient_doc(), headers=api.system())
    assert r.status_code in (400, 404)


def test_unknown_type_and_not_found(api):
    assert api.client.get("/Foo/1", headers=api.system()).status_code == 404
    r = api.client.get("/Patient/nope", headers=api.system())
    assert r.status_code == 404 and r.json()["issue"][0]["code"] == "not-found"
    assert api.client.get("/Patient/nope/_history/3", headers=api.system()).status_code == 404


def test_invalid_body_is_422_with_expression(api):
    r = api.client.post(
        "/Patient",
        json={"resourceType": "Patient", "birthDate": "not-a-date"},
        headers=api.system(),
    )
    assert r.status_code == 422
    assert r.json()["issue"][0]["expression"]


def test_required_binding_enforced(api):
    r = api.client.post(
        "/Patient", json={"resourceType": "Patient", "gender": "banana"}, headers=api.system()
    )
    assert r.status_code == 422 and "required binding" in r.text


def test_malformed_json_and_wrong_type(api):
    r = api.client.post("/Patient", content=b"{oops", headers=api.system())
    assert r.status_code == 400
    r = api.client.post("/Patient", json={"resourceType": "Observation"}, headers=api.system())
    assert r.status_code == 400
    assert api.client.post("/Patient", content=b"", headers=api.system()).status_code == 400


def test_dangling_reference_rejected(api):
    r = api.client.post("/Observation", json=obs_doc("does-not-exist"), headers=api.system())
    assert r.status_code == 422 and "do not exist" in r.text


def test_patient_reference_required_and_typed(api, make):
    bad = obs_doc("x")
    bad["subject"] = {"reference": "Practitioner/1"}
    assert api.client.post("/Observation", json=bad, headers=api.system()).status_code == 422
    del bad["subject"]
    assert api.client.post("/Observation", json=bad, headers=api.system()).status_code == 422


def test_invariants(api, make):
    p = make(patient_doc())
    no_value = obs_doc(p["id"])
    del no_value["valueQuantity"]
    assert api.client.post("/Observation", json=no_value, headers=api.system()).status_code == 422
    bad_period = {
        "resourceType": "Encounter",
        "status": "finished",
        "class": {"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode", "code": "AMB"},
        "subject": {"reference": f"Patient/{p['id']}"},
        "period": {"start": "2024-02-01", "end": "2024-01-01"},
    }
    r = api.client.post("/Encounter", json=bad_period, headers=api.system())
    assert r.status_code == 422 and "per-1" in r.text
    cond = cond_doc(p["id"])
    del cond["clinicalStatus"]
    assert api.client.post("/Condition", json=cond, headers=api.system()).status_code == 422


def test_cannot_delete_referenced_resource(api, make):
    p = make(patient_doc())
    make(obs_doc(p["id"]))
    r = api.client.delete(f"/Patient/{p['id']}", headers=api.system())
    assert r.status_code == 409 and "still referenced" in r.text


def test_json_patch(api, make):
    p = make(patient_doc())
    r = api.client.patch(
        f"/Patient/{p['id']}",
        json=[{"op": "replace", "path": "/gender", "value": "male"}],
        headers=api.system(),
    )
    assert (
        r.status_code == 200
        and r.json()["gender"] == "male"
        and r.json()["meta"]["versionId"] == "2"
    )
    bad = api.client.patch(
        f"/Patient/{p['id']}",
        json=[{"op": "replace", "path": "/nothing", "value": 1}],
        headers=api.system(),
    )
    assert bad.status_code == 400
    idc = api.client.patch(
        f"/Patient/{p['id']}",
        json=[{"op": "replace", "path": "/id", "value": "zzz"}],
        headers=api.system(),
    )
    assert idc.status_code == 400
    assert (
        api.client.patch(f"/Patient/{p['id']}", json={"op": "x"}, headers=api.system()).status_code
        == 400
    )


def test_conditional_create(api):
    doc = patient_doc(identifier=[{"system": "urn:test", "value": "CC-1"}])
    h = {**api.system(), "If-None-Exist": "identifier=urn:test|CC-1"}
    first = api.client.post("/Patient", json=doc, headers=h)
    second = api.client.post("/Patient", json=doc, headers=h)
    assert first.status_code == 201 and second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    api.client.post("/Patient", json=doc, headers=api.system())  # a duplicate sneaks in
    third = api.client.post("/Patient", json=doc, headers=h)
    assert third.status_code == 412


def test_conditional_update_and_delete(api):
    doc = patient_doc(identifier=[{"system": "urn:test", "value": "CU-1"}])
    r = api.client.put("/Patient?identifier=urn:test|CU-1", json=doc, headers=api.system())
    assert r.status_code == 201
    pid = r.json()["id"]
    r2 = api.client.put(
        "/Patient?identifier=urn:test|CU-1", json={**doc, "gender": "male"}, headers=api.system()
    )
    assert r2.status_code == 200 and r2.json()["id"] == pid and r2.json()["gender"] == "male"
    assert api.client.put("/Patient", json=doc, headers=api.system()).status_code == 400
    assert (
        api.client.delete("/Patient?identifier=urn:test|CU-1", headers=api.system()).status_code
        == 204
    )
    assert api.client.get(f"/Patient/{pid}", headers=api.system()).status_code == 410
    assert api.client.delete("/Patient", headers=api.system()).status_code == 400


def test_auditevent_is_read_only_for_clients(api):
    ev = {
        "resourceType": "AuditEvent",
        "type": {"code": "rest"},
        "recorded": "2024-01-01T00:00:00Z",
        "outcome": "0",
        "agent": [{"requestor": True}],
        "source": {"observer": {"display": "x"}},
    }
    assert api.client.post("/AuditEvent", json=ev, headers=api.system()).status_code == 405


def test_health_ready_metadata_openapi(api):
    assert api.client.get("/health").json() == {"status": "ok"}
    assert api.client.get("/ready").json() == {"status": "ready"}
    cs = api.client.get("/metadata").json()
    assert cs["resourceType"] == "CapabilityStatement"
    types = {r["type"] for r in cs["rest"][0]["resource"]}
    assert {"Patient", "Observation", "Consent", "AuditEvent"} <= types
    assert api.client.get("/openapi.json").status_code == 200
    sc = api.client.get("/.well-known/smart-configuration").json()
    assert sc["token_endpoint"].endswith("/auth/token")


def test_unknown_route_returns_operation_outcome(api):
    r = api.client.get("/a/b/c/d/e/f", headers=api.system())
    assert r.status_code == 404 and r.json()["resourceType"] == "OperationOutcome"
    r = api.client.get("/Patient?_count=abc", headers=api.system())
    assert r.status_code == 400


def test_validate_operation_does_not_store(api):
    h = api.system()
    ok = api.client.post("/Patient/$validate", json=patient_doc(), headers=h)
    assert ok.status_code == 200 and ok.json()["issue"][0]["severity"] == "information"
    bad = api.client.post(
        "/Patient/$validate", json={"resourceType": "Patient", "gender": "zzz"}, headers=h
    )
    assert bad.status_code == 422 and bad.json()["issue"][0]["code"] == "code-invalid"
    assert api.client.get("/Patient?_summary=count", headers=h).json()["total"] == 0
    assert (
        api.client.post(
            "/Patient/$validate", json=patient_doc(), headers=api.role("auditor")
        ).status_code
        == 403
    )
    assert (
        api.client.post(
            "/Patient/$validate", json={"resourceType": "Observation"}, headers=h
        ).status_code
        == 400
    )
