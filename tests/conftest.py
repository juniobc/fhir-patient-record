from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from fhir_ehr.api.app import create_app
from fhir_ehr.config import Settings
from fhir_ehr.db import Base
from fhir_ehr.security.tokens import issue_token

FHIR = {"Content-Type": "application/fhir+json"}


@pytest.fixture
def settings() -> Settings:
    url = os.environ.get("EHR_TEST_DATABASE_URL") or "sqlite+pysqlite://"
    return Settings(database_url=url, base_url="http://testserver", auto_create_schema=False)


@pytest.fixture
def app(settings: Settings) -> Iterator[Any]:
    application = create_app(settings, create_tables=True)
    engine = application.state.engine
    if not settings.database_url.startswith("sqlite"):
        Base.metadata.drop_all(engine)
    with TestClient(application):  # runs lifespan (creates tables)
        yield application
        if not settings.database_url.startswith("sqlite"):
            with engine.begin() as conn:
                for t in reversed(Base.metadata.sorted_tables):
                    conn.execute(text(f"DELETE FROM {t.name}"))


class Api:
    """Tiny test helper around TestClient with role-based tokens."""

    def __init__(self, app: Any, settings: Settings) -> None:
        self.client = TestClient(app)
        self.settings = settings

    def token(
        self,
        roles: list[str],
        scope: str,
        *,
        patient: str | None = None,
        practitioner: str | None = None,
        org: str | None = None,
        sub: str = "tester",
    ) -> str:
        return issue_token(
            self.settings,
            subject=sub,
            roles=roles,
            scope=scope,
            patient=patient,
            practitioner=practitioner,
            organization=org,
        )[0]

    def headers(self, token: str, **extra: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}", **FHIR, **extra}

    def system(self) -> dict[str, str]:
        return self.headers(self.token(["system"], "system/*.cruds", sub="system-test"))

    def clinician(
        self, practitioner: str | None = "prac-1", org: str | None = "org-1"
    ) -> dict[str, str]:
        return self.headers(
            self.token(
                ["clinician"], "user/*.cruds", sub="dr-test", practitioner=practitioner, org=org
            )
        )

    def patient(self, pid: str) -> dict[str, str]:
        return self.headers(self.token(["patient"], "patient/*.rs", patient=pid, sub="pat"))

    def role(self, role: str, scope: str = "user/*.cruds") -> dict[str, str]:
        return self.headers(self.token([role], scope, sub=f"{role}-test"))


@pytest.fixture
def api(app: Any, settings: Settings) -> Api:
    return Api(app, settings)


def patient_doc(family: str = "Silva", given: str = "Ana", **extra: Any) -> dict[str, Any]:
    return {
        "resourceType": "Patient",
        "name": [{"family": family, "given": [given]}],
        "gender": "female",
        "birthDate": "1980-05-17",
        **extra,
    }


def obs_doc(
    pid: str,
    code: str = "8867-4",
    value: float = 72,
    date: str = "2024-03-01T10:00:00Z",
    **extra: Any,
) -> dict[str, Any]:
    return {
        "resourceType": "Observation",
        "status": "final",
        "category": [
            {
                "coding": [
                    {
                        "system": "http://terminology.hl7.org/CodeSystem/observation-category",
                        "code": "vital-signs",
                    }
                ]
            }
        ],
        "code": {"coding": [{"system": "http://loinc.org", "code": code}]},
        "subject": {"reference": f"Patient/{pid}"},
        "effectiveDateTime": date,
        "valueQuantity": {
            "value": value,
            "unit": "/min",
            "system": "http://unitsofmeasure.org",
            "code": "/min",
        },
        **extra,
    }


def cond_doc(
    pid: str, code: str = "38341003", status: str = "active", **extra: Any
) -> dict[str, Any]:
    return {
        "resourceType": "Condition",
        "clinicalStatus": {
            "coding": [
                {
                    "system": "http://terminology.hl7.org/CodeSystem/condition-clinical",
                    "code": status,
                }
            ]
        },
        "code": {"coding": [{"system": "http://snomed.info/sct", "code": code}]},
        "subject": {"reference": f"Patient/{pid}"},
        **extra,
    }


@pytest.fixture
def make(api: Api) -> Any:
    """Create a resource as the system user and return the stored JSON."""

    def _make(doc: dict[str, Any]) -> dict[str, Any]:
        r = api.client.post(f"/{doc['resourceType']}", json=doc, headers=api.system())
        assert r.status_code == 201, r.text
        return r.json()

    return _make
