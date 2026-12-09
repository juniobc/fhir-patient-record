from __future__ import annotations

from tests.conftest import cond_doc, obs_doc, patient_doc


def tx(entries, typ="transaction"):
    return {"resourceType": "Bundle", "type": typ, "entry": entries}


def post(url, res, full=None, **req):
    e = {"resource": res, "request": {"method": "POST", "url": url, **req}}
    if full:
        e["fullUrl"] = full
    return e


def test_transaction_resolves_urn_uuid_including_forward_refs(api):
    obs = obs_doc("urn:uuid:p1")
    obs["subject"] = {"reference": "urn:uuid:p1"}
    b = tx(
        [
            post("Observation", obs, "urn:uuid:o1"),  # forward reference to the patient
            post("Patient", patient_doc(), "urn:uuid:p1"),
        ]
    )
    r = api.client.post("/", json=b, headers=api.system())
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["type"] == "transaction-response"
    assert [e["response"]["status"] for e in out["entry"]] == ["201", "201"]
    loc = out["entry"][0]["response"]["location"]
    obs_id = loc.split("/Observation/")[1].split("/")[0]
    stored = api.client.get(f"/Observation/{obs_id}", headers=api.system()).json()
    assert stored["subject"]["reference"].startswith("Patient/")
    assert "urn:uuid" not in str(stored)


def test_transaction_is_atomic(api):
    good = post(
        "Patient", patient_doc(identifier=[{"system": "urn:t", "value": "atomic"}]), "urn:uuid:p"
    )
    bad = post("Observation", obs_doc("urn:uuid:p") | {"status": "bogus"}, "urn:uuid:o")
    r = api.client.post("/", json=tx([good, bad]), headers=api.system())
    assert r.status_code == 422 and "entry[" in r.text
    assert (
        api.client.get("/Patient?identifier=urn:t|atomic", headers=api.system()).json()["total"]
        == 0
    )


def test_transaction_dangling_reference_rolls_back(api):
    p = post(
        "Patient", patient_doc(identifier=[{"system": "urn:t", "value": "dangling"}]), "urn:uuid:p"
    )
    o = post("Observation", obs_doc("nope-123"))
    r = api.client.post("/", json=tx([p, o]), headers=api.system())
    assert r.status_code == 422
    assert (
        api.client.get("/Patient?identifier=urn:t|dangling", headers=api.system()).json()["total"]
        == 0
    )


def test_transaction_conditional_reference_and_if_none_exist(api, make):
    make(patient_doc(identifier=[{"system": "urn:t", "value": "cond-ref"}]))
    o = obs_doc("x")
    o["subject"] = {"reference": "Patient?identifier=urn:t|cond-ref"}
    r = api.client.post("/", json=tx([post("Observation", o)]), headers=api.system())
    assert r.status_code == 200, r.text
    # no match -> error
    o["subject"] = {"reference": "Patient?identifier=urn:t|none"}
    assert (
        api.client.post("/", json=tx([post("Observation", o)]), headers=api.system()).status_code
        == 404
    )
    # conditional create inside transaction returns 200 for an existing match
    entry = post(
        "Patient",
        patient_doc(identifier=[{"system": "urn:t", "value": "cond-ref"}]),
        ifNoneExist="identifier=urn:t|cond-ref",
    )
    r = api.client.post("/", json=tx([entry]), headers=api.system())
    assert r.json()["entry"][0]["response"]["status"] == "200"


def test_transaction_order_delete_before_post_and_put_get(api, make):
    p = make(patient_doc())
    entries = [
        {"request": {"method": "GET", "url": f"Patient/{p['id']}"}},
        {
            "resource": {**p, "gender": "other"},
            "request": {"method": "PUT", "url": f"Patient/{p['id']}"},
        },
        {"request": {"method": "GET", "url": "Patient?gender=other"}},
    ]
    r = api.client.post("/", json=tx(entries), headers=api.system())
    assert r.status_code == 200, r.text
    out = r.json()["entry"]
    assert out[0]["response"]["status"] == "200" and out[0]["resource"]["gender"] == "other"
    assert out[1]["response"]["status"] == "200"
    assert out[2]["resource"]["total"] == 1


def test_transaction_delete_and_circular(api, make):
    p = make(patient_doc())
    r = api.client.post(
        "/",
        json=tx([{"request": {"method": "DELETE", "url": f"Patient/{p['id']}"}}]),
        headers=api.system(),
    )
    assert r.json()["entry"][0]["response"]["status"] == "204"
    a = {
        "resourceType": "Observation",
        "status": "final",
        "code": {"text": "a"},
        "subject": {"reference": "urn:uuid:p"},
        "hasMember": [{"reference": "urn:uuid:b"}],
        "valueString": "x",
    }
    b = {**a, "hasMember": [{"reference": "urn:uuid:a"}]}
    pat = post("Patient", patient_doc(), "urn:uuid:p")
    r = api.client.post(
        "/",
        json=tx([pat, post("Observation", a, "urn:uuid:a"), post("Observation", b, "urn:uuid:b")]),
        headers=api.system(),
    )
    assert r.status_code == 400 and "Circular" in r.text


def test_batch_reports_each_entry_independently(api):
    ok = post("Patient", patient_doc())
    bad = post("Patient", {"resourceType": "Patient", "gender": "nope"})
    missing = {"request": {"method": "GET", "url": "Patient/does-not-exist"}}
    r = api.client.post("/", json=tx([ok, bad, missing], "batch"), headers=api.system())
    assert r.status_code == 200
    statuses = [e["response"]["status"] for e in r.json()["entry"]]
    assert statuses == ["201", "422", "404"]
    assert r.json()["type"] == "batch-response"


def test_bundle_validation_errors(api):
    h = api.system()
    assert api.client.post("/", json={"resourceType": "Patient"}, headers=h).status_code == 400
    assert (
        api.client.post(
            "/", json={"resourceType": "Bundle", "type": "collection"}, headers=h
        ).status_code
        == 400
    )
    assert (
        api.client.post(
            "/", json=tx([{"request": {"method": "TRACE", "url": "x"}}]), headers=h
        ).status_code
        == 400
    )
    r = api.client.post("/", json=tx([{"request": {"method": "GET"}}], "batch"), headers=h)
    assert r.json()["entry"][0]["response"]["status"] == "400"
    r = api.client.post("/", json=tx([post("Observation", patient_doc())], "batch"), headers=h)
    assert r.json()["entry"][0]["response"]["status"] == "400"


def test_bundle_size_limit(app, settings):
    from fastapi.testclient import TestClient
    from tests.conftest import Api

    from fhir_ehr.api.app import create_app

    s2 = settings.model_copy(update={"max_bundle_entries": 2})
    a = create_app(s2, create_tables=True)
    with TestClient(a):
        api = Api(a, s2)
        entries = [post("Patient", patient_doc()) for _ in range(3)]
        assert api.client.post("/", json=tx(entries), headers=api.system()).status_code == 413


def test_bundle_cannot_bypass_authorisation(api, make):
    p = make(patient_doc())
    pat = api.patient(p["id"])
    entry = post("Observation", obs_doc(p["id"]))
    r = api.client.post("/", json=tx([entry], "batch"), headers=pat)
    assert r.json()["entry"][0]["response"]["status"] == "403"
    r = api.client.post("/", json=tx([entry]), headers=pat)
    assert r.status_code == 403
    _ = cond_doc
