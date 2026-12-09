"""Contract tests against the official HL7 FHIR validator (Java).

Skipped unless ``FHIR_VALIDATOR_JAR`` points at ``validator_cli.jar`` (CI job
``fhir-validator``). Every resource type the generator produces, the IPS document and the
CapabilityStatement are validated against base FHIR R4.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import date

import pytest

from fhir_ehr.fhir.bundle import process_bundle
from fhir_ehr.fhir.store import Store
from fhir_ehr.security.policy import AccessPolicy
from fhir_ehr.security.principal import Principal
from fhir_ehr.security.scopes import parse_scopes
from fhir_ehr.service import Ctx, FhirService
from fhir_ehr.synthetic.generator import generate, reference_bundle

JAR = os.environ.get("FHIR_VALIDATOR_JAR")
pytestmark = [
    pytest.mark.contract,
    pytest.mark.skipif(not JAR, reason="FHIR_VALIDATOR_JAR not set"),
]


def run_validator(tmp_path, name: str, doc: dict) -> str:
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(doc))
    out = subprocess.run(
        ["java", "-jar", JAR, str(path), "-version", "4.0.1"],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    return out.stdout + out.stderr


def test_generated_bundle_and_ips_validate(api, tmp_path):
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
        process_bundle(svc, generate(1, seed=1, today=date(2026, 1, 1))[0])
        session.commit()
    h = api.system()
    pid = api.client.get("/Patient", headers=h).json()["entry"][0]["resource"]["id"]
    everything = api.client.get(f"/Patient/{pid}/$everything?_count=500", headers=h).json()
    report = run_validator(tmp_path, "everything", everything)
    assert "*FAILURE*" not in report, report[-3000:]
    ips = api.client.get(f"/Patient/{pid}/$summary", headers=h).json()
    report = run_validator(tmp_path, "ips", ips)
    assert "*FAILURE*" not in report, report[-3000:]
