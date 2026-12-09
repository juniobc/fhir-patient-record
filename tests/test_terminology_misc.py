from __future__ import annotations

import json

from fhir_ehr import cli
from fhir_ehr.config import Settings, get_settings
from fhir_ehr.fhir.util import fold, parse_instant, split_reference
from fhir_ehr.terminology import data, service


def test_terminology_operations(api):
    c = api.client
    vs = c.get("/ValueSet/$expand?url=http://example.org/fhir/ValueSet/observation-category").json()
    assert vs["expansion"]["total"] >= 5
    filt = c.get(
        "/ValueSet/$expand?url=http://example.org/fhir/ValueSet/condition-code&filter=asthma"
    ).json()
    assert [x["code"] for x in filt["expansion"]["contains"]] == ["195967001", "J45"]
    assert c.get("/ValueSet/$expand?url=http://x/unknown").status_code == 404
    ok = c.get(
        "/ValueSet/$validate-code?url=http://example.org/fhir/ValueSet/allergy-substance"
        "&system=http://snomed.info/sct&code=256349002"
    ).json()
    assert (
        ok["parameter"][0]["valueBoolean"] is True and ok["parameter"][1]["valueString"] == "Peanut"
    )
    bad = c.get(
        "/ValueSet/$validate-code?url=http://example.org/fhir/ValueSet/allergy-substance&code=1"
    ).json()
    assert bad["parameter"][0]["valueBoolean"] is False
    assert c.get("/ValueSet/$validate-code?url=nope&code=1").status_code == 404
    look = c.get("/CodeSystem/$lookup?system=http://loinc.org&code=8867-4").json()
    assert look["parameter"][1]["valueString"] == "Heart rate"
    assert c.get("/CodeSystem/$lookup?system=http://loinc.org&code=nope").status_code == 404
    assert c.get("/ValueSet/ips-section").json()["resourceType"] == "ValueSet"
    assert c.get("/ValueSet/nope").status_code == 404


def test_terminology_data_is_consistent():
    for vs_id in data.VALUE_SETS:
        members = service.value_set_members(vs_id)
        assert members, vs_id
        for system, code, display in members:
            assert service.lookup(system, code) == display
    assert service.vs_id_from_url("http://x/ValueSet/ips-section") == "ips-section"
    assert service.vs_id_from_url("http://x/ValueSet/zzz") is None


def test_util_helpers():
    assert fold("  Conceição ") == "conceicao"
    assert split_reference("http://h/fhir/Patient/1/_history/3") == ("Patient", "1")
    assert split_reference("Patient/1") == ("Patient", "1")
    assert split_reference("urn:uuid:abc") is None and split_reference("nonsense") is None
    assert parse_instant("2024").year == 2024 and parse_instant("2024-05").month == 5
    assert parse_instant("2024-05-01T10:00:00+02:00").hour == 8


def test_cli_seed_and_openapi(tmp_path, monkeypatch, capsys):
    db = tmp_path / "cli.db"
    monkeypatch.setenv("EHR_DATABASE_URL", f"sqlite+pysqlite:///{db}")
    get_settings.cache_clear()
    try:
        assert cli.main(["seed", "--patients", "3", "--seed", "5"]) == 0
        assert "Loaded 3 synthetic patients" in capsys.readouterr().out
        assert cli.main(["seed", "--patients", "3"]) == 0
        assert "already has patients" in capsys.readouterr().out
        assert cli.main(["seed", "--patients", "1", "--force"]) == 0
        capsys.readouterr()
        assert cli.main(["openapi"]) == 0
        spec = json.loads(capsys.readouterr().out)
        assert "/Patient/{pid}/$summary" in spec["paths"]
    finally:
        get_settings.cache_clear()


def test_settings_defaults_flag_dev_secret():
    assert Settings().is_dev_secret
    assert not Settings(jwt_secret="a-real-secret-value-that-is-long-enough").is_dev_secret


def test_openapi_documents_core_operations(api):
    spec = api.client.get("/openapi.json").json()
    paths = spec["paths"]
    for p in (
        "/{rtype}",
        "/{rtype}/{rid}",
        "/{rtype}/{rid}/_history/{vid}",
        "/metadata",
        "/Patient/{pid}/$everything",
        "/Patient/{pid}/$deidentify",
        "/auth/token",
    ):
        assert p in paths, p
    assert spec["info"]["title"] == "fhir-patient-record"
