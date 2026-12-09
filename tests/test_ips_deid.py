from __future__ import annotations

import json
from datetime import date

import pytest
from fhir.resources.R4B.bundle import Bundle
from tests.conftest import obs_doc, patient_doc

from fhir_ehr.deid.anonymize import Deidentifier, residual_identifiers
from fhir_ehr.deid.llm_guard import LLMGateway, PrivacyViolation
from fhir_ehr.fhir.bundle import process_bundle
from fhir_ehr.fhir.store import Store
from fhir_ehr.security.policy import AccessPolicy
from fhir_ehr.security.principal import Principal
from fhir_ehr.security.scopes import parse_scopes
from fhir_ehr.service import Ctx, FhirService
from fhir_ehr.synthetic.generator import generate, reference_bundle


@pytest.fixture
def loaded(api):
    """A synthetic dataset loaded through the real pipeline; returns the patient ids."""
    app = api.client.app
    principal = Principal("seed", frozenset({"system"}), parse_scopes("system/*.cruds"))
    with app.state.session_factory() as session:
        svc = FhirService(
            Ctx(
                session,
                api.settings,
                principal,
                Store(session, api.settings),
                AccessPolicy(session, api.settings, principal),
            )
        )
        process_bundle(svc, reference_bundle())
        for b in generate(12, seed=11, today=date(2026, 1, 1)):
            process_bundle(svc, b)
        session.commit()
    return [
        e["resource"]["id"]
        for e in api.client.get("/Patient?_count=100", headers=api.system()).json()["entry"]
    ]


def richest(api, ids):
    best = max(
        ids,
        key=lambda i: api.client.get(f"/Patient/{i}/$everything", headers=api.system()).json()[
            "total"
        ],
    )
    return best


# ------------------------------------------------------------------------- $everything


def test_everything_returns_compartment_and_linked_resources(api, loaded):
    pid = richest(api, loaded)
    b = api.client.get(f"/Patient/{pid}/$everything?_count=1000", headers=api.clinician()).json()
    kinds = [e["resource"]["resourceType"] for e in b["entry"]]
    assert kinds[0] == "Patient" and "Encounter" in kinds and "Observation" in kinds
    assert "Organization" in kinds and "Practitioner" in kinds  # linked reference data
    assert not [k for k in kinds if k == "AuditEvent"]
    for e in b["entry"]:
        res = e["resource"]
        assert (
            res["resourceType"] in ("Practitioner", "Organization", "Provenance")
            or json.dumps(res).count(f"Patient/{pid}") >= 1
            or res["id"] == pid
        )
    paged = api.client.get(f"/Patient/{pid}/$everything?_count=2", headers=api.system()).json()
    assert any(link["relation"] == "next" for link in paged["link"])
    only = api.client.get(
        f"/Patient/{pid}/$everything?_type=Observation", headers=api.system()
    ).json()
    assert {
        e["resource"]["resourceType"] for e in only["entry"] if e["search"]["mode"] == "match"
    } == {"Observation"}
    assert api.client.get("/Patient/nope/$everything", headers=api.system()).status_code == 404
    # a researcher or admin may not use $everything
    assert (
        api.client.get(f"/Patient/{pid}/$everything", headers=api.role("researcher")).status_code
        == 403
    )


# ------------------------------------------------------------------------------- IPS


def test_ips_document_is_valid_and_self_contained(api, loaded):
    pid = richest(api, loaded)
    r = api.client.get(f"/Patient/{pid}/$summary", headers=api.clinician())
    assert r.status_code == 200
    doc = r.json()
    Bundle.model_validate(doc)  # structurally valid R4B
    assert doc["type"] == "document" and doc["meta"]["profile"][0].endswith("Bundle-uv-ips")
    comp = doc["entry"][0]["resource"]
    assert comp["resourceType"] == "Composition"
    assert comp["type"]["coding"][0]["code"] == "60591-5"
    codes = [s["code"]["coding"][0]["code"] for s in comp["section"]]
    assert codes[:3] == ["11450-4", "48765-2", "10160-0"]  # required IPS sections, in order
    assert all("div" in s["text"] for s in comp["section"])
    # every reference resolves to an entry of the document
    urls = {e["fullUrl"] for e in doc["entry"]}
    from fhir_ehr.fhir.util import walk_references

    for e in doc["entry"]:
        for c, k in walk_references(e["resource"]):
            ref = c[k]
            full = ref if ref.startswith(("urn:", "http")) else f"http://testserver/{ref}"
            assert full in urls, (e["resource"]["resourceType"], ref)


def test_ips_empty_required_sections_carry_empty_reason(api, make):
    p = make(patient_doc())
    doc = api.client.get(f"/Patient/{p['id']}/$summary", headers=api.clinician()).json()
    Bundle.model_validate(doc)
    comp = doc["entry"][0]["resource"]
    assert len(comp["section"]) == 3
    assert all(
        s["emptyReason"]["coding"][0]["code"] == "unavailable" and "entry" not in s
        for s in comp["section"]
    )
    assert [e["resource"]["resourceType"] for e in doc["entry"]] == ["Composition", "Patient"]


def test_ips_excludes_entered_in_error_and_inactive_meds(api, make):
    p = make(patient_doc())
    ok = {
        "resourceType": "Condition",
        "subject": {"reference": f"Patient/{p['id']}"},
        "clinicalStatus": {
            "coding": [
                {
                    "system": "http://terminology.hl7.org/CodeSystem/condition-clinical",
                    "code": "active",
                }
            ]
        },
        "code": {"text": "Real problem"},
    }
    bad = {
        **ok,
        "code": {"text": "Wrong entry"},
        "verificationStatus": {
            "coding": [
                {
                    "system": "http://terminology.hl7.org/CodeSystem/condition-ver-status",
                    "code": "entered-in-error",
                }
            ]
        },
    }
    make(ok), make(bad)
    med = {
        "resourceType": "MedicationRequest",
        "status": "stopped",
        "intent": "order",
        "medicationCodeableConcept": {"text": "Old drug"},
        "subject": {"reference": f"Patient/{p['id']}"},
    }
    make(med)
    doc = api.clinician()
    text = api.client.get(f"/Patient/{p['id']}/$summary", headers=doc).text
    assert "Real problem" in text and "Wrong entry" not in text and "Old drug" not in text


def test_ips_respects_consent_and_patient_context(api, make):
    ana, bob = make(patient_doc("Silva")), make(patient_doc("Smith"))
    assert (
        api.client.get(f"/Patient/{ana['id']}/$summary", headers=api.patient(ana["id"])).status_code
        == 200
    )
    assert (
        api.client.get(f"/Patient/{bob['id']}/$summary", headers=api.patient(ana["id"])).status_code
        == 403
    )
    make(
        {
            "resourceType": "Consent",
            "status": "active",
            "patient": {"reference": f"Patient/{ana['id']}"},
            "scope": {
                "coding": [
                    {
                        "system": "http://terminology.hl7.org/CodeSystem/consentscope",
                        "code": "patient-privacy",
                    }
                ]
            },
            "category": [{"coding": [{"system": "http://loinc.org", "code": "59284-0"}]}],
            "provision": {"type": "deny"},
        }
    )
    assert (
        api.client.get(f"/Patient/{ana['id']}/$summary", headers=api.clinician()).status_code == 403
    )
    assert (
        api.client.get(f"/Patient/{ana['id']}/$summary", headers=api.patient(ana["id"])).status_code
        == 200
    )
    assert api.client.get("/Patient/zzz/$summary", headers=api.system()).status_code == 404


# --------------------------------------------------------------------------- de-identification


def test_pseudonymize_removes_direct_identifiers_and_is_consistent(api, loaded):
    pid = richest(api, loaded)
    src = api.client.get(f"/Patient/{pid}/$everything?_count=1000", headers=api.system()).json()
    docs = [e["resource"] for e in src["entry"]]
    patient = next(d for d in docs if d["id"] == pid)
    out1 = api.client.get(f"/Patient/{pid}/$deidentify", headers=api.role("researcher")).json()
    out2 = api.client.get(f"/Patient/{pid}/$deidentify", headers=api.role("researcher")).json()
    assert out1["entry"] == out2["entry"]  # deterministic
    blob = json.dumps(out1)
    assert residual_identifiers(blob, patient) == []
    assert patient["name"][0]["family"] not in blob and pid not in blob
    p_out = next(e["resource"] for e in out1["entry"] if e["resource"]["resourceType"] == "Patient")
    assert "name" not in p_out and "telecom" not in p_out
    assert p_out["identifier"][0]["system"] == "urn:fhir-patient-record:pseudonym"
    assert len(p_out["birthDate"]) == 4
    assert all(a.keys() <= {"state", "country", "postalCode"} for a in p_out.get("address", []))
    assert p_out["meta"]["security"][0]["code"] == "PSEUDED"
    # references still link up within the output
    ids = {f"{e['resource']['resourceType']}/{e['resource']['id']}" for e in out1["entry"]}
    from fhir_ehr.fhir.util import walk_references

    for e in out1["entry"]:
        for c, k in walk_references(e["resource"]):
            assert c[k] in ids, c[k]
    # clinical content survives
    assert any(e["resource"]["resourceType"] == "Observation" for e in out1["entry"])


def test_date_shift_preserves_intervals_and_anonymize_generalises():
    docs = [
        {
            "resourceType": "Patient",
            "id": "p1",
            "birthDate": "1980-05-17",
            "gender": "female",
            "name": [{"family": "Moraes", "given": ["Livia"]}],
        },
        {
            "resourceType": "Observation",
            "id": "o1",
            "status": "final",
            "code": {"text": "x"},
            "subject": {"reference": "Patient/p1"},
            "effectiveDateTime": "2024-03-01T10:00:00Z",
            "issued": "2024-03-04T10:00:00Z",
        },
    ]
    d = Deidentifier(b"k" * 16, "pseudonymize")
    out = d.deidentify_documents(docs, "p1")
    obs = out[1]
    from fhir_ehr.fhir.util import parse_instant

    gap = parse_instant(obs["issued"]) - parse_instant(obs["effectiveDateTime"])
    assert gap.days == 3
    assert obs["effectiveDateTime"][:10] != "2024-03-01"  # really shifted
    other = Deidentifier(b"other-key-other-k", "pseudonymize").deidentify_documents(docs, "p1")
    assert other[0]["id"] != out[0]["id"]  # key-dependent
    anon = Deidentifier(b"k" * 16, "anonymize").deidentify_documents(docs, "p1")
    assert anon[1]["effectiveDateTime"] == "2024" and anon[0]["birthDate"] == "1980"
    assert anon[1]["subject"]["reference"].startswith("Patient/")


def test_elderly_birth_year_is_capped_and_free_text_scrubbed():
    now = __import__("datetime").datetime(2026, 1, 1)
    docs = [
        {
            "resourceType": "Patient",
            "id": "p9",
            "birthDate": "1920-01-01",
            "deceasedDateTime": "2020-02-02",
            "name": [{"family": "Quintana", "given": ["Rosa"]}],
            "identifier": [{"system": "urn:m", "value": "MRN123456"}],
            "address": [
                {
                    "line": ["12 Secret Lane"],
                    "city": "Smallville",
                    "state": "ZZ",
                    "postalCode": "12345-678",
                }
            ],
        },
        {
            "resourceType": "Condition",
            "id": "c9",
            "subject": {"reference": "Patient/p9"},
            "code": {
                "text": "Rosa Quintana reports pain; call +55 11 91234-5678 or rosa@example.org, "
                "MRN123456, seen on 2024-03-05 at 12 Secret Lane"
            },
            "note": [{"text": "See https://portal.example.org/x ; Quintana family contact"}],
            "extension": [{"url": "http://x", "valueString": "Rosa"}],
        },
        {
            "resourceType": "DocumentReference",
            "id": "d9",
            "status": "current",
            "subject": {"reference": "Patient/p9"},
            "content": [
                {
                    "attachment": {
                        "contentType": "text/plain",
                        "data": "Um9zYQ==",
                        "url": "http://x/y",
                    }
                }
            ],
        },
    ]
    out = Deidentifier(b"k" * 16, "anonymize", now=now).deidentify_documents(docs, "p9")
    p = out[0]
    assert p["birthDate"] == "1936" and p["deceasedDateTime"] == "2020"
    assert p["address"] == [{"state": "ZZ", "postalCode": "123"}]
    blob = json.dumps(out)
    for leak in (
        "Rosa",
        "Quintana",
        "MRN123456",
        "rosa@example.org",
        "91234",
        "Secret Lane",
        "portal.example.org",
        "2024-03-05",
        "Um9zYQ==",
    ):
        assert leak not in blob, leak
    assert out[2]["content"][0]["attachment"] == {"contentType": "text/plain"}
    assert "extension" not in out[1]


def test_deidentify_authorisation_and_consent(api, make):
    p = make(patient_doc())
    assert (
        api.client.get(
            f"/Patient/{p['id']}/$deidentify?mode=bogus", headers=api.role("researcher")
        ).status_code
        == 400
    )
    assert (
        api.client.get(f"/Patient/{p['id']}/$deidentify", headers=api.clinician()).status_code
        == 403
    )
    assert (
        api.client.get(f"/Patient/{p['id']}/$deidentify", headers=api.patient(p["id"])).status_code
        == 403
    )
    assert (
        api.client.get(
            f"/Patient/{p['id']}/$deidentify?mode=anonymize", headers=api.role("researcher")
        ).status_code
        == 200
    )
    # a researcher token without Patient read scope is refused
    scoped = api.headers(api.token(["researcher"], "user/Observation.rs"))
    assert api.client.get(f"/Patient/{p['id']}/$deidentify", headers=scoped).status_code == 403
    make(
        {
            "resourceType": "Consent",
            "status": "active",
            "patient": {"reference": f"Patient/{p['id']}"},
            "scope": {
                "coding": [
                    {
                        "system": "http://terminology.hl7.org/CodeSystem/consentscope",
                        "code": "research",
                    }
                ]
            },
            "category": [{"coding": [{"system": "http://loinc.org", "code": "59284-0"}]}],
            "provision": {"type": "deny"},
        }
    )
    assert (
        api.client.get(
            f"/Patient/{p['id']}/$deidentify", headers=api.role("researcher")
        ).status_code
        == 403
    )
    # and the access attempt is in the audit trail
    ev = api.client.get("/AuditEvent?_count=100", headers=api.role("auditor")).json()["entry"]
    assert any(e["resource"]["subtype"][0]["code"] == "operation" for e in ev)


# -------------------------------------------------------------------------- LLM gateway


def test_llm_gateway_sends_only_deidentified_context(api, make):
    p = make(
        patient_doc(
            "Quintanilha", "Zélia", identifier=[{"system": "urn:mrn", "value": "ZZ-998877"}]
        )
    )
    make(obs_doc(p["id"]))
    docs = [
        e["resource"]
        for e in api.client.get(f"/Patient/{p['id']}/$everything", headers=api.system()).json()[
            "entry"
        ]
    ]
    seen: list[str] = []
    gw = LLMGateway(lambda prompt: seen.append(prompt) or "ok", b"k" * 16)
    assert gw.ask("Summarise the vital signs.", docs, p["id"]) == "ok"
    prompt = seen[0]
    assert "Heart rate" in prompt and "birth year=1980" in prompt
    assert "Quintanilha" not in prompt and "Zélia" not in prompt and "ZZ-998877" not in prompt
    assert p["id"] not in prompt
    # an identifier smuggled in through the question is caught before anything is sent
    with pytest.raises(PrivacyViolation):
        gw.ask("What is wrong with Quintanilha?", docs, p["id"])
    assert len(seen) == 1
