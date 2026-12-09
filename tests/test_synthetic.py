from __future__ import annotations

from datetime import date

from tests.conftest import Api  # noqa: F401

from fhir_ehr.fhir import validation
from fhir_ehr.synthetic.generator import generate, reference_bundle


def test_generator_is_deterministic_and_valid():
    a = generate(12, seed=7, today=date(2026, 1, 1))
    b = generate(12, seed=7, today=date(2026, 1, 1))
    assert a == b
    assert generate(12, seed=8, today=date(2026, 1, 1)) != a
    kinds = set()
    for bundle in [*a, reference_bundle()]:
        for e in bundle["entry"]:
            res = e["resource"]
            kinds.add(res["resourceType"])
            if "id" in res:
                continue
            errors = [
                i
                for i in validation.validate(res)
                if i["severity"] == "error"
                and "required by this server" not in i["diagnostics"]
                and "urn:uuid" not in str(res)
            ]
            assert not errors, (res["resourceType"], errors)
    assert {
        "Patient",
        "Encounter",
        "Observation",
        "Condition",
        "MedicationRequest",
        "DiagnosticReport",
        "Immunization",
        "DocumentReference",
    } <= kinds


def test_no_real_looking_identifiers():
    text = str(generate(30, seed=1))
    assert "urn:example:synthetic-mrn" in text
    assert "cpf" not in text.lower() and "ssn" not in text.lower()


def test_seed_loads_through_the_api_pipeline(api):
    from fhir_ehr.fhir.bundle import process_bundle
    from fhir_ehr.fhir.store import Store
    from fhir_ehr.security.policy import AccessPolicy
    from fhir_ehr.security.principal import Principal
    from fhir_ehr.security.scopes import parse_scopes
    from fhir_ehr.service import Ctx, FhirService

    app = api.client.app
    principal = Principal("seed", frozenset({"system"}), parse_scopes("system/*.cruds"))
    with app.state.session_factory() as session:
        store = Store(session, api.settings)
        svc = FhirService(
            Ctx(
                session,
                api.settings,
                principal,
                store,
                AccessPolicy(session, api.settings, principal),
            )
        )
        process_bundle(svc, reference_bundle())
        for bundle in generate(5, seed=3):
            out = process_bundle(svc, bundle)
            assert all(e["response"]["status"].startswith("2") for e in out["entry"])
        session.commit()
    h = api.system()
    assert api.client.get("/Patient", headers=h).json()["total"] == 5
    assert api.client.get("/Observation?_summary=count", headers=h).json()["total"] > 10
    assert api.client.get("/Organization/demo-org-1", headers=h).status_code == 200
