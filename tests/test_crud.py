from __future__ import annotations

from tests.conftest import patient_doc


def test_create_read_roundtrip(api, make):
    p = make(patient_doc())
    assert p["meta"]["versionId"] == "1"
    r = api.client.get(f"/Patient/{p['id']}", headers=api.system())
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/fhir+json")
    assert r.headers["etag"] == 'W/"1"'
    assert r.json()["name"][0]["family"] == "Silva"


def test_unauthenticated_is_401(api):
    r = api.client.get("/Patient/1")
    assert r.status_code == 401
    assert r.json()["resourceType"] == "OperationOutcome"
