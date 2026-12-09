from __future__ import annotations

import pytest
from tests.conftest import patient_doc

from fhir_ehr.mapping import hl7v2, legacy_csv, rnds

ORU = "\r".join(
    [
        "MSH|^~\\&|LAB|HOSP|EHR|CLINIC|20240301101500||ORU^R01|MSG0001|P|2.5",
        "PID|1||MRN-77^^^HOSPA^MR||Doe^Jane^Q||19800517|F|||1 Test St^^Example City^ZZ^12345^XX",
        "OBR|1|||58410-2^CBC panel^LN|||20240301093000",
        "OBX|1|NM|718-7^Hemoglobin^LN||13.2|g/dL|12-16|N|||F|||20240301093000",
        "OBX|2|NM|GLI^Glicose^L||98|mg/dL|||||F",
        "OBX|3|ST|NOTE^Comment^L||Sample hemolysed\\T\\ re-collected||||||F",
        "OBX|4|NM|XXX^Unknown^L||5|u|||||F",
        "OBX|5|CE|ZZZ^Weird^L||abc||||||F",
    ]
)


def test_hl7v2_oru_conversion():
    out = hl7v2.convert(ORU)
    entries = out.bundle["entry"]
    patient = entries[0]["resource"]
    assert patient["name"] == [{"family": "Doe", "given": ["Jane", "Q"]}]
    assert patient["gender"] == "female" and patient["birthDate"] == "1980-05-17"
    assert patient["identifier"][0] == {"value": "MRN-77", "system": "urn:hl7v2:authority:HOSPA"}
    assert patient["address"][0]["city"] == "Example City"
    assert entries[0]["request"]["ifNoneExist"] == "identifier=urn:hl7v2:authority:HOSPA|MRN-77"
    obs = [e["resource"] for e in entries[1:]]
    assert obs[0]["code"]["coding"][0] == {
        "system": "http://loinc.org",
        "code": "718-7",
        "display": "Hemoglobin",
    }
    assert obs[0]["valueQuantity"] == {
        "value": 13.2,
        "unit": "g/dL",
        "system": "http://unitsofmeasure.org",
        "code": "g/dL",
    }
    assert obs[0]["effectiveDateTime"] == "2024-03-01T09:30:00+00:00"
    assert obs[1]["code"]["coding"][0]["code"] == "2339-0"  # local GLI -> LOINC
    assert obs[2]["valueString"] == "Sample hemolysed& re-collected"
    assert obs[3]["code"] == {"text": "Unknown"}  # unmapped kept as text
    assert any("no mapping" in w for w in out.warnings)
    assert any("not supported" in w for w in out.warnings)
    assert len(obs) == 4


def test_hl7v2_errors_and_adt():
    with pytest.raises(hl7v2.Hl7Error):
        hl7v2.convert("PID|1")
    with pytest.raises(hl7v2.Hl7Error):
        hl7v2.convert("MSH|^~\\&|A|B|C|D|2024||ORM^O01|1|P|2.5\rPID|1")
    with pytest.raises(hl7v2.Hl7Error):
        hl7v2.convert("MSH|^~\\&|A|B|C|D|2024||ADT^A01|1|P|2.5\rEVN|A01")
    adt = hl7v2.convert("MSH|^~\\&|A|B|C|D|20240101||ADT^A01|1|P|2.5\rPID|1||9||Roe^Rick||2001|X")
    assert adt.bundle["entry"][0]["resource"]["birthDate"] == "2001"
    assert any("unknown administrative sex" in w for w in adt.warnings)
    assert len(adt.bundle["entry"]) == 1


def test_hl7v2_bundle_is_importable_via_api(api):
    r = api.client.post("/$convert-hl7v2", content=ORU.replace("\r", "\n"), headers=api.system())
    assert r.status_code == 200 and "X-Conversion-Warnings" in r.headers
    imp = api.client.post("/", json=r.json(), headers=api.system())
    assert imp.status_code == 200, imp.text
    assert api.client.get("/Observation?code=718-7", headers=api.system()).json()["total"] == 1
    # re-import is idempotent for the patient (ifNoneExist)
    api.client.post("/", json=r.json(), headers=api.system())
    assert api.client.get("/Patient?identifier=MRN-77", headers=api.system()).json()["total"] == 1
    assert (
        api.client.post("/$convert-hl7v2", content="garbage", headers=api.system()).status_code
        == 400
    )
    assert (
        api.client.post("/$convert-hl7v2", content=ORU, headers=api.role("patient")).status_code
        == 403
    )


PATIENTS = (
    "id;nome;sexo;nascimento;cidade\n1;Maria da Silva;F;17/05/1980;Cidade Exemplo\n"
    ";Sem Id;M;01/01/2000;X\n2;Joao Souza;Z;31/02/2000;\n"
)
EXAMS = (
    "paciente_id;data;codigo;valor;unidade\n1;01/03/2024;GLI;98,5;mg/dL\n1;01/03/2024;ZZZ;1;u\n"
    "9;01/03/2024;GLI;1;mg/dL\n1;01/03/2024;HB;abc;g/dL\n"
)


def test_legacy_csv_conversion_and_api(api):
    bundle, warnings = legacy_csv.convert(PATIENTS, EXAMS)
    kinds = [e["resource"]["resourceType"] for e in bundle["entry"]]
    assert kinds == ["Patient", "Patient", "Observation"]
    obs = bundle["entry"][-1]["resource"]
    assert obs["valueQuantity"]["value"] == 98.5 and obs["effectiveDateTime"] == "2024-03-01"
    assert bundle["entry"][0]["resource"]["name"] == [{"family": "Silva", "given": ["Maria", "da"]}]
    assert bundle["entry"][1]["resource"]["gender"] == "unknown"
    assert len(warnings) == 6
    r = api.client.post(
        "/$convert-legacy-csv", json={"patients": PATIENTS, "exams": EXAMS}, headers=api.system()
    )
    assert r.status_code == 200
    assert api.client.post("/", json=r.json(), headers=api.system()).status_code == 200
    assert (
        api.client.post("/$convert-legacy-csv", json={"x": 1}, headers=api.system()).status_code
        == 400
    )
    assert (
        api.client.post("/$convert-legacy-csv", json={}, headers=api.role("admin")).status_code
        == 403
    )


# documentation example numbers (check digits valid; not tied to any real person)
CPF_OK = "123.456.789-09"


def test_cpf_and_cns_validation():
    assert rnds.valid_cpf(CPF_OK) and rnds.valid_cpf("12345678909")
    assert not rnds.valid_cpf("123.456.789-10")
    assert not rnds.valid_cpf("111.111.111-11")
    assert not rnds.valid_cpf("123")

    # CNS: build valid numbers from the algorithm
    def make_cns(pis: str) -> str:
        total = sum(int(c) * (15 - i) for i, c in enumerate(pis))
        rest = total % 11
        dv = 11 - rest if rest else 0
        if dv == 10:
            total += 2
            dv = 11 - (total % 11)
            return pis + "001" + str(dv)
        return pis + "000" + str(dv)

    ok = make_cns("10000000000")
    assert rnds.valid_cns(ok) and not rnds.valid_cns(ok[:-1] + str((int(ok[-1]) + 1) % 10))
    assert not rnds.valid_cns("123")
    prov = "7" + "0" * 13
    for last in range(10):  # provisional CNS: weighted sum divisible by 11
        cand = prov + str(last)
        if rnds.valid_cns(cand):
            break
    else:
        pytest.fail("no provisional CNS found")
    assert not rnds.valid_cns("3" + "0" * 14)


def test_rnds_patient_and_condition_mapping():
    p = {**patient_doc(), "id": "1", "identifier": [{"system": "urn:mrn", "value": "A"}]}
    out = rnds.to_rnds_patient(p, cpf=CPF_OK)
    systems = {i["system"] for i in out["identifier"]}
    assert systems == {"urn:mrn", rnds.RNDS_URIS["cpf"]}
    assert out["meta"]["profile"] == [rnds.RNDS_URIS["patient_profile"]]
    assert "meta" not in p  # input untouched
    with pytest.raises(rnds.RndsMappingError):
        rnds.to_rnds_patient(p)
    with pytest.raises(rnds.RndsMappingError):
        rnds.to_rnds_patient(p, cpf="000.000.000-00")
    with pytest.raises(rnds.RndsMappingError):
        rnds.to_rnds_patient(p, cns="1")
    cond = {
        "resourceType": "Condition",
        "code": {
            "coding": [
                {"system": rnds.WHO_ICD10, "code": "I10"},
                {"system": "http://snomed.info/sct", "code": "38341003"},
            ]
        },
    }
    mapped = rnds.to_rnds_condition(cond)
    assert [c["system"] for c in mapped["code"]["coding"]] == [
        rnds.RNDS_URIS["icd10"],
        "http://snomed.info/sct",
    ]
    docs = rnds.to_rnds_documents(
        [p, cond, {"resourceType": "Consent", "id": "c"}], {"Patient/1": {"cpf": CPF_OK}}
    )
    assert [d["resourceType"] for d in docs] == ["Patient", "Condition"]
