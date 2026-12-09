from __future__ import annotations

import pytest
from tests.conftest import cond_doc, obs_doc, patient_doc


@pytest.fixture
def data(api, make):
    org = make({"resourceType": "Organization", "name": "Clínica Central"})
    ana = make(
        patient_doc(
            "Silva",
            "Ana",
            identifier=[{"system": "urn:mrn", "value": "A-1"}],
            managingOrganization={"reference": f"Organization/{org['id']}"},
        )
    )
    jose = make(
        patient_doc(
            "Conceição",
            "José",
            gender="male",
            birthDate="1950-01-01",
            identifier=[{"system": "urn:mrn", "value": "B-2"}],
            address=[{"city": "Goiânia", "country": "BR"}],
        )
    )
    bob = make(patient_doc("Smith", "Bob", gender="male", birthDate="2001-09-30"))
    o1 = make(obs_doc(ana["id"], "8867-4", 72, "2024-03-01T10:00:00Z"))
    o2 = make(obs_doc(ana["id"], "8867-4", 130, "2024-06-15T08:30:00Z"))
    o3 = make(obs_doc(jose["id"], "8310-5", 38.5, "2023-12-31T23:00:00Z"))
    c1 = make(cond_doc(ana["id"], "38341003"))
    c2 = make(cond_doc(jose["id"], "44054006", "resolved"))
    return {
        "org": org,
        "ana": ana,
        "jose": jose,
        "bob": bob,
        "o1": o1,
        "o2": o2,
        "o3": o3,
        "c1": c1,
        "c2": c2,
    }


def ids(bundle, mode="match"):
    return {
        e["resource"]["id"]
        for e in bundle.get("entry", [])
        if e.get("search", {}).get("mode", "match") == mode
    }


def s(api, path, **kw):
    r = api.client.get(path, headers=api.system(), **kw)
    assert r.status_code == 200, r.text
    return r.json()


def test_token_search_system_code_and_forms(api, data):
    sys_ = "http://loinc.org"
    assert ids(s(api, f"/Observation?code={sys_}|8867-4")) == {data["o1"]["id"], data["o2"]["id"]}
    assert len(ids(s(api, "/Observation?code=8867-4"))) == 2
    assert len(ids(s(api, f"/Observation?code={sys_}|"))) == 3
    assert len(ids(s(api, "/Observation?code=8867-4,8310-5"))) == 3  # OR
    assert ids(s(api, "/Observation?code=|8867-4")) == set()  # no-system form
    assert len(ids(s(api, "/Observation?code:not=8867-4"))) == 1


def test_token_text_and_status(api, data):
    assert ids(s(api, "/Condition?clinical-status=resolved")) == {data["c2"]["id"]}
    assert ids(s(api, "/Patient?gender=male")) == {data["jose"]["id"], data["bob"]["id"]}
    assert ids(s(api, "/Patient?identifier=urn:mrn|A-1")) == {data["ana"]["id"]}
    assert ids(s(api, "/Patient?identifier=B-2")) == {data["jose"]["id"]}


def test_string_search_accent_and_case_insensitive(api, data):
    assert ids(s(api, "/Patient?family=conceicao")) == {data["jose"]["id"]}
    assert ids(s(api, "/Patient?given=JOSE")) == {data["jose"]["id"]}
    assert ids(s(api, "/Patient?family=sil")) == {data["ana"]["id"]}  # prefix
    assert ids(s(api, "/Patient?family:contains=ilv")) == {data["ana"]["id"]}
    assert ids(s(api, "/Patient?family:exact=Silva")) == {data["ana"]["id"]}
    assert ids(s(api, "/Patient?family:exact=silva")) == set()
    assert ids(s(api, "/Patient?address-city=goiania")) == {data["jose"]["id"]}
    assert len(ids(s(api, "/Patient?name=ana,jose"))) == 2


def test_date_prefixes(api, data):
    o1, o2, o3 = (data[k]["id"] for k in ("o1", "o2", "o3"))
    assert ids(s(api, "/Observation?date=2024")) == {o1, o2}
    assert ids(s(api, "/Observation?date=2024-03")) == {o1}
    assert ids(s(api, "/Observation?date=gt2024-03-01")) == {o2}  # strictly after that day
    assert ids(s(api, "/Observation?date=ge2024-03-01")) == {o1, o2}
    assert ids(s(api, "/Observation?date=ge2024-06-15T08:30:00Z")) == {o2}
    assert ids(s(api, "/Observation?date=lt2024-01-01")) == {o3}
    assert ids(s(api, "/Observation?date=le2023-12-31")) == {o3}
    assert ids(s(api, "/Observation?date=sa2024-03-01T10:00:00Z")) == {o2}
    assert ids(s(api, "/Observation?date=eb2024-01-01")) == {o3}
    assert ids(s(api, "/Observation?date=ne2024")) == {o3}
    assert ids(s(api, "/Observation?date=ge2024-01-01&date=lt2024-04-01")) == {o1}  # AND
    assert ids(s(api, "/Observation?date=ap2024-03-01")) >= {o1}
    assert ids(s(api, "/Patient?birthdate=lt1960")) == {data["jose"]["id"]}


def test_quantity_search(api, data):
    o2 = data["o2"]["id"]
    assert ids(s(api, "/Observation?value-quantity=gt100")) == {o2}
    assert ids(s(api, "/Observation?value-quantity=72")) == {data["o1"]["id"]}
    assert ids(s(api, "/Observation?value-quantity=130|http://unitsofmeasure.org|/min")) == {o2}
    assert ids(s(api, "/Observation?value-quantity=130||/min")) == {o2}
    assert ids(s(api, "/Observation?value-quantity=130|http://unitsofmeasure.org|mg")) == set()
    assert ids(s(api, "/Observation?value-quantity=le72")) == {data["o1"]["id"], data["o3"]["id"]}
    assert ids(s(api, "/Observation?value-quantity=38.5")) == {data["o3"]["id"]}


def test_reference_search_and_chaining(api, data):
    ana = data["ana"]["id"]
    assert ids(s(api, f"/Observation?subject=Patient/{ana}")) == {
        data["o1"]["id"],
        data["o2"]["id"],
    }
    assert ids(s(api, f"/Observation?patient={ana}")) == {data["o1"]["id"], data["o2"]["id"]}
    assert ids(s(api, f"/Observation?subject:Patient={ana}")) == {
        data["o1"]["id"],
        data["o2"]["id"],
    }
    assert ids(s(api, "/Observation?subject:Patient.family=conceicao")) == {data["o3"]["id"]}
    assert ids(s(api, "/Observation?patient.name=ana&code=8867-4")) == {
        data["o1"]["id"],
        data["o2"]["id"],
    }
    # two-level chain: Observation -> Patient -> Organization
    assert len(ids(s(api, "/Observation?patient.organization.name=clinica"))) == 2
    assert ids(s(api, "/Patient?organization.name=nothing")) == set()


def test_reverse_chaining_has(api, data):
    assert ids(s(api, "/Patient?_has:Observation:patient:code=8310-5")) == {data["jose"]["id"]}
    assert ids(s(api, "/Patient?_has:Condition:patient:clinical-status=active")) == {
        data["ana"]["id"]
    }


def test_missing_modifier(api, data):
    assert ids(s(api, "/Patient?address-city:missing=false")) == {data["jose"]["id"]}
    assert len(ids(s(api, "/Patient?address-city:missing=true"))) == 2
    assert ids(s(api, "/Patient?organization:missing=false")) == {data["ana"]["id"]}


def test_id_and_last_updated(api, data):
    assert ids(s(api, f"/Patient?_id={data['ana']['id']},{data['bob']['id']}")) == {
        data["ana"]["id"],
        data["bob"]["id"],
    }
    assert len(ids(s(api, "/Patient?_lastUpdated=gt2000-01-01"))) == 3
    assert ids(s(api, "/Patient?_lastUpdated=lt2000-01-01")) == set()


def test_paging_sort_total(api, data):
    page1 = s(api, "/Observation?_count=2&_sort=date")
    assert page1["total"] == 3 and len(page1["entry"]) == 2
    rel = {link["relation"]: link["url"] for link in page1["link"]}
    assert "next" in rel and "previous" not in rel
    assert [e["resource"]["id"] for e in page1["entry"]] == [data["o3"]["id"], data["o1"]["id"]]
    nxt = api.client.get(rel["next"].replace("http://testserver", ""), headers=api.system()).json()
    assert [e["resource"]["id"] for e in nxt["entry"]] == [data["o2"]["id"]]
    assert {link["relation"] for link in nxt["link"]} >= {"self", "previous"}
    desc = s(api, "/Observation?_sort=-date")
    assert desc["entry"][0]["resource"]["id"] == data["o2"]["id"]
    assert (
        next(e["resource"]["id"] for e in s(api, "/Patient?_sort=family")["entry"])
        == data["jose"]["id"]
    )
    assert (
        next(e["resource"]["id"] for e in s(api, "/Observation?_sort=value-quantity")["entry"])
        == data["o3"]["id"]
    )
    assert s(api, "/Observation?_summary=count")["total"] == 3
    assert "entry" not in s(api, "/Observation?_summary=count")
    assert "total" not in s(api, "/Observation?_total=none")
    assert len(s(api, "/Observation?_count=1000")["entry"]) == 3  # capped, not rejected


def test_include_and_revinclude(api, data):
    b = s(api, f"/Observation?_id={data['o1']['id']}&_include=Observation:subject")
    assert ids(b) == {data["o1"]["id"]} and ids(b, "include") == {data["ana"]["id"]}
    b = s(
        api,
        f"/Patient?_id={data['ana']['id']}&_revinclude=Observation:patient&_revinclude=Condition:patient",
    )
    assert ids(b, "include") == {data["o1"]["id"], data["o2"]["id"], data["c1"]["id"]}
    # iterate: Observation -> Patient -> Organization
    b = s(
        api,
        f"/Observation?_id={data['o1']['id']}&_include=Observation:patient"
        "&_include:iterate=Patient:organization",
    )
    assert ids(b, "include") == {data["ana"]["id"], data["org"]["id"]}
    b = s(api, f"/Observation?_id={data['o1']['id']}&_include=*")
    assert data["ana"]["id"] in ids(b, "include")


def test_elements_subsetting(api, data):
    b = s(api, f"/Patient?_id={data['ana']['id']}&_elements=gender")
    res = b["entry"][0]["resource"]
    assert "gender" in res and "name" not in res
    assert any(t["code"] == "SUBSETTED" for t in res["meta"]["tag"])


def test_search_errors_and_lenient(api, data):
    assert api.client.get("/Patient?nonsense=1", headers=api.system()).status_code == 400
    r = api.client.get(
        "/Patient?nonsense=1", headers={**api.system(), "Prefer": "handling=lenient"}
    )
    assert r.status_code == 200
    for bad in (
        "/Patient?birthdate=gt20xx",
        "/Observation?value-quantity=abc",
        "/Observation?subject=Foo/",
        "/Patient?_sort=bogus",
        "/Patient?_offset=-1",
        "/Patient?name.x=1",
        "/Patient?_has:Observation:code:code=1",
        "/Patient?_has:bad",
    ):
        assert api.client.get(bad, headers=api.system()).status_code == 400, bad


def test_post_search_and_compartment_search(api, data):
    r = api.client.post(
        "/Patient/_search",
        data={"family": "silva"},
        headers={"Authorization": api.system()["Authorization"]},
    )
    assert r.status_code == 200 and r.json()["total"] == 1
    b = s(api, f"/Patient/{data['ana']['id']}/Observation")
    assert ids(b) == {data["o1"]["id"], data["o2"]["id"]}


def test_deleted_resources_not_searchable(api, data):
    api.client.delete(f"/Observation/{data['o3']['id']}", headers=api.system())
    assert ids(s(api, "/Observation?code=8310-5")) == set()


def test_updates_reindex(api, data):
    p = data["bob"]
    api.client.put(
        f"/Patient/{p['id']}", json={**p, "name": [{"family": "Newname"}]}, headers=api.system()
    )
    assert ids(s(api, "/Patient?family=smith")) == set()
    assert ids(s(api, "/Patient?family=newname")) == {p["id"]}
