"""Deterministic generator of fictional patient records (Synthea-like, hand-rolled).

Every name, address, identifier and value is invented. Identifiers use the clearly fake
system ``urn:example:synthetic-mrn``; no government-style identifiers are generated.
The same ``seed`` always yields the same dataset.
"""

from __future__ import annotations

import base64
import random
import uuid
from datetime import date, datetime, timedelta
from typing import Any

SYN_MRN = "urn:example:synthetic-mrn"
LOINC, SNOMED, ATC, CVX = (
    "http://loinc.org",
    "http://snomed.info/sct",
    "http://www.whocc.no/atc",
    "http://hl7.org/fhir/sid/cvx",
)
UCUM = "http://unitsofmeasure.org"
OBS_CAT = "http://terminology.hl7.org/CodeSystem/observation-category"
COND_CLIN = "http://terminology.hl7.org/CodeSystem/condition-clinical"
COND_VER = "http://terminology.hl7.org/CodeSystem/condition-ver-status"
ALG_CLIN = "http://terminology.hl7.org/CodeSystem/allergyintolerance-clinical"
ALG_VER = "http://terminology.hl7.org/CodeSystem/allergyintolerance-verification"

GIVEN_F = [
    "Ana",
    "Beatriz",
    "Carla",
    "Daniela",
    "Elisa",
    "Fernanda",
    "Giovana",
    "Helena",
    "Isabel",
    "Julia",
    "Mary",
    "Susan",
    "Emma",
    "Olivia",
]
GIVEN_M = [
    "Bruno",
    "Carlos",
    "Diego",
    "Eduardo",
    "Felipe",
    "Gustavo",
    "Henrique",
    "Igor",
    "João",
    "Lucas",
    "John",
    "Michael",
    "Daniel",
    "Liam",
]
FAMILY = [
    "Almeida",
    "Barbosa",
    "Cardoso",
    "Dias",
    "Esteves",
    "Ferraz",
    "Gomes",
    "Lacerda",
    "Moraes",
    "Nogueira",
    "Oliveira",
    "Pereira",
    "Quintana",
    "Ramos",
    "Teixeira",
    "Smith",
    "Johnson",
    "Miller",
    "Brown",
    "Weber",
]
CITIES = [
    ("Cidade Exemplo", "ZZ", "BR"),
    ("Vila Modelo", "ZZ", "BR"),
    ("Springfield Test", "ZZ", "US"),
    ("Beispielstadt", "ZZ", "DE"),
]

# (snomed code, display, min age) chronic conditions with a matching drug and lab/vital
CONDITIONS = [
    ("38341003", "Hypertensive disorder, systemic arterial", 35, "C09AA05", "ramipril"),
    ("44054006", "Diabetes mellitus type 2", 40, "A10BA02", "metformin"),
    ("195967001", "Asthma", 5, "R03AC02", "salbutamol"),
    ("40930008", "Hypothyroidism", 30, "H03AA01", "levothyroxine sodium"),
    ("84114007", "Heart failure", 60, "C07AB02", "metoprolol"),
    ("35489007", "Depressive disorder", 20, None, None),
]
ALLERGENS = [("764146007", "Penicillin"), ("256349002", "Peanut"), ("111088007", "Latex")]
REACTIONS = [("271807003", "Skin rash"), ("247472004", "Hives"), ("39579001", "Anaphylaxis")]
VACCINES = [
    ("140", "Influenza, seasonal, injectable, preservative free"),
    ("115", "Tdap"),
    ("208", "COVID-19, mRNA, LNP-S, PF, 30 mcg/0.3 mL dose"),
]
PROCEDURES = [
    ("80146002", "Appendectomy"),
    ("73761001", "Colonoscopy"),
    ("399208008", "Plain chest X-ray"),
]

REF_ORGS = [
    {
        "resourceType": "Organization",
        "id": "demo-org-1",
        "name": "Synthetic General Hospital",
        "active": True,
        "type": [
            {
                "coding": [
                    {
                        "system": "http://terminology.hl7.org/CodeSystem/organization-type",
                        "code": "prov",
                    }
                ]
            }
        ],
    },
    {
        "resourceType": "Organization",
        "id": "demo-org-2",
        "name": "Synthetic Community Clinic",
        "active": True,
    },
]
REF_PRACTITIONERS = [
    {
        "resourceType": "Practitioner",
        "id": "demo-practitioner-1",
        "active": True,
        "name": [{"family": "Alves", "given": ["Rita"], "prefix": ["Dr."]}],
        "gender": "female",
    },
    {
        "resourceType": "Practitioner",
        "id": "demo-practitioner-2",
        "active": True,
        "name": [{"family": "Costa", "given": ["Paulo"], "prefix": ["Dr."]}],
        "gender": "male",
    },
]


def _cc(system: str, code: str, display: str, text: str | None = None) -> dict[str, Any]:
    cc: dict[str, Any] = {"coding": [{"system": system, "code": code, "display": display}]}
    if text:
        cc["text"] = text
    return cc


def _q(value: float, unit: str, code: str | None = None) -> dict[str, Any]:
    return {"value": value, "unit": unit, "system": UCUM, "code": code or unit}


def reference_bundle() -> dict[str, Any]:
    """Practitioners and Organizations with fixed ids (used by the demo logins)."""
    entries = [
        {"resource": r, "request": {"method": "PUT", "url": f"{r['resourceType']}/{r['id']}"}}
        for r in [*REF_ORGS, *REF_PRACTITIONERS]
    ]
    return {"resourceType": "Bundle", "type": "transaction", "entry": entries}


class _Builder:
    def __init__(self, rng: random.Random, today: date) -> None:
        self.rng = rng
        self.today = today
        self.entries: list[dict[str, Any]] = []

    def add(self, resource: dict[str, Any]) -> str:
        full = f"urn:uuid:{uuid.UUID(int=self.rng.getrandbits(128), version=4)}"
        self.entries.append(
            {
                "fullUrl": full,
                "resource": resource,
                "request": {"method": "POST", "url": resource["resourceType"]},
            }
        )
        return full


def _dt(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def patient_bundle(index: int, rng: random.Random, today: date) -> dict[str, Any]:
    b = _Builder(rng, today)
    female = rng.random() < 0.5
    given = rng.choice(GIVEN_F if female else GIVEN_M)
    family = rng.choice(FAMILY)
    age = rng.choice(
        [rng.randint(1, 17), rng.randint(18, 49), rng.randint(40, 70), rng.randint(60, 92)]
    )
    birth = today - timedelta(days=age * 365 + rng.randint(0, 364))
    city, state, country = rng.choice(CITIES)
    org = rng.choice(REF_ORGS)["id"]
    prac = rng.choice(REF_PRACTITIONERS)["id"]
    patient = {
        "resourceType": "Patient",
        "identifier": [{"system": SYN_MRN, "value": f"SYN-{index:06d}"}],
        "active": True,
        "name": [{"use": "official", "family": family, "given": [given]}],
        "gender": "female" if female else "male",
        "birthDate": birth.isoformat(),
        "address": [
            {
                "use": "home",
                "line": [f"{rng.randint(1, 999)} Example Street"],
                "city": city,
                "state": state,
                "postalCode": f"{rng.randint(10000, 99999)}",
                "country": country,
            }
        ],
        "telecom": [
            {"system": "phone", "value": f"+00-555-{rng.randint(1000, 9999)}", "use": "mobile"}
        ],
        "managingOrganization": {"reference": f"Organization/{org}"},
        "generalPractitioner": [{"reference": f"Practitioner/{prac}"}],
    }
    pref = b.add(patient)
    subject = {"reference": pref}

    # ---- encounters + vital signs
    visits = rng.randint(1, 4)
    last_enc = None
    for v in range(visits):
        when = datetime.combine(today, datetime.min.time()) - timedelta(
            days=rng.randint(10, 900) + v * 30, hours=-rng.randint(8, 16)
        )
        enc = {
            "resourceType": "Encounter",
            "status": "finished",
            "class": {
                "system": "http://terminology.hl7.org/CodeSystem/v3-ActCode",
                "code": "AMB",
                "display": "ambulatory",
            },
            "type": [_cc(SNOMED, "185349003", "Encounter for check up")],
            "subject": subject,
            "participant": [{"individual": {"reference": f"Practitioner/{prac}"}}],
            "period": {"start": _dt(when), "end": _dt(when + timedelta(minutes=30))},
            "serviceProvider": {"reference": f"Organization/{org}"},
        }
        eref = b.add(enc)
        last_enc = eref
        sys_bp = rng.randint(105, 165) if age > 35 else rng.randint(95, 130)
        dia_bp = rng.randint(60, 100)
        vitals = [
            ("85354-9", "Blood pressure panel with all children optional", None),
            ("8867-4", "Heart rate", _q(rng.randint(55, 105), "/min")),
            ("8310-5", "Body temperature", _q(round(rng.uniform(36.0, 37.6), 1), "Cel")),
            (
                "29463-7",
                "Body weight",
                _q(round(rng.uniform(45, 110) if age > 16 else rng.uniform(12, 55), 1), "kg"),
            ),
        ]
        for code, display, qty in vitals:
            obs: dict[str, Any] = {
                "resourceType": "Observation",
                "status": "final",
                "category": [_cc(OBS_CAT, "vital-signs", "Vital Signs")],
                "code": _cc(LOINC, code, display),
                "subject": subject,
                "encounter": {"reference": eref},
                "effectiveDateTime": _dt(when),
            }
            if code == "85354-9":
                obs["component"] = [
                    {
                        "code": _cc(LOINC, "8480-6", "Systolic blood pressure"),
                        "valueQuantity": _q(sys_bp, "mm[Hg]"),
                    },
                    {
                        "code": _cc(LOINC, "8462-4", "Diastolic blood pressure"),
                        "valueQuantity": _q(dia_bp, "mm[Hg]"),
                    },
                ]
            else:
                obs["valueQuantity"] = qty
            b.add(obs)

    # ---- chronic conditions, matching medications and labs
    chosen = [c for c in CONDITIONS if age >= c[2] and rng.random() < 0.35]
    for code, display, _min_age, atc, drug in chosen:
        onset = today - timedelta(days=rng.randint(200, 3000))
        b.add(
            {
                "resourceType": "Condition",
                "clinicalStatus": {"coding": [{"system": COND_CLIN, "code": "active"}]},
                "verificationStatus": {"coding": [{"system": COND_VER, "code": "confirmed"}]},
                "category": [
                    {
                        "coding": [
                            {
                                "system": "http://terminology.hl7.org/CodeSystem/condition-category",
                                "code": "problem-list-item",
                            }
                        ]
                    }
                ],
                "code": _cc(SNOMED, code, display),
                "subject": subject,
                "onsetDateTime": onset.isoformat(),
                "recordedDate": onset.isoformat(),
                **({"encounter": {"reference": last_enc}} if last_enc else {}),
            }
        )
        if atc:
            b.add(
                {
                    "resourceType": "MedicationRequest",
                    "status": "active",
                    "intent": "order",
                    "medicationCodeableConcept": _cc(ATC, atc, drug or ""),
                    "subject": subject,
                    "authoredOn": onset.isoformat(),
                    "requester": {"reference": f"Practitioner/{prac}"},
                    "dosageInstruction": [{"text": "Take as directed (synthetic example)"}],
                }
            )
        if code == "44054006":
            b.add(
                {
                    "resourceType": "Observation",
                    "status": "final",
                    "category": [_cc(OBS_CAT, "laboratory", "Laboratory")],
                    "code": _cc(LOINC, "4548-4", "Hemoglobin A1c/Hemoglobin.total in Blood"),
                    "subject": subject,
                    "effectiveDateTime": _dt(
                        datetime.combine(today, datetime.min.time()) - timedelta(days=45)
                    ),
                    "valueQuantity": _q(round(rng.uniform(6.2, 9.4), 1), "%"),
                }
            )

    if age >= 18:
        # a CBC-style lab panel as a DiagnosticReport with result Observations
        when = datetime.combine(today, datetime.min.time()) - timedelta(days=rng.randint(20, 200))
        results = []
        for code, display, lo, hi, unit in [
            ("718-7", "Hemoglobin [Mass/volume] in Blood", 11.0, 16.5, "g/dL"),
            ("6690-2", "Leukocytes [#/volume] in Blood by Automated count", 4.0, 11.0, "10*3/uL"),
            ("777-3", "Platelets [#/volume] in Blood by Automated count", 150, 400, "10*3/uL"),
        ]:
            results.append(
                {
                    "reference": b.add(
                        {
                            "resourceType": "Observation",
                            "status": "final",
                            "category": [_cc(OBS_CAT, "laboratory", "Laboratory")],
                            "code": _cc(LOINC, code, display),
                            "subject": subject,
                            "effectiveDateTime": _dt(when),
                            "valueQuantity": _q(round(rng.uniform(lo, hi), 1), unit),
                        }
                    )
                }
            )
        b.add(
            {
                "resourceType": "DiagnosticReport",
                "status": "final",
                "category": [
                    _cc("http://terminology.hl7.org/CodeSystem/v2-0074", "LAB", "Laboratory")
                ],
                "code": _cc(LOINC, "58410-2", "CBC panel - Blood by Automated count"),
                "subject": subject,
                "effectiveDateTime": _dt(when),
                "issued": _dt(when + timedelta(hours=4)),
                "result": results,
            }
        )

    # ---- allergies
    if rng.random() < 0.3:
        code, display = rng.choice(ALLERGENS)
        rcode, rdisplay = rng.choice(REACTIONS)
        b.add(
            {
                "resourceType": "AllergyIntolerance",
                "clinicalStatus": {"coding": [{"system": ALG_CLIN, "code": "active"}]},
                "verificationStatus": {"coding": [{"system": ALG_VER, "code": "confirmed"}]},
                "type": "allergy",
                "category": ["medication" if code == "764146007" else "food"],
                "criticality": "high" if rcode == "39579001" else "low",
                "code": _cc(SNOMED, code, display),
                "patient": subject,
                "reaction": [{"manifestation": [_cc(SNOMED, rcode, rdisplay)]}],
            }
        )

    # ---- immunizations / procedures / note
    for code, display in rng.sample(VACCINES, k=rng.randint(0, 2)):
        d = today - timedelta(days=rng.randint(30, 700))
        b.add(
            {
                "resourceType": "Immunization",
                "status": "completed",
                "vaccineCode": _cc(CVX, code, display),
                "patient": subject,
                "occurrenceDateTime": d.isoformat(),
                "primarySource": True,
            }
        )
    if age > 25 and rng.random() < 0.25:
        code, display = rng.choice(PROCEDURES)
        b.add(
            {
                "resourceType": "Procedure",
                "status": "completed",
                "code": _cc(SNOMED, code, display),
                "subject": subject,
                "performedDateTime": _dt(
                    datetime.combine(today, datetime.min.time())
                    - timedelta(days=rng.randint(100, 2500))
                ),
            }
        )
    note = f"Synthetic outpatient note for {given} {family}. Stable. Follow-up in 6 months."
    b.add(
        {
            "resourceType": "DocumentReference",
            "status": "current",
            "type": _cc(LOINC, "34108-1", "Outpatient Note"),
            "subject": subject,
            "date": _dt(datetime.combine(today, datetime.min.time()) - timedelta(days=3)),
            "content": [
                {
                    "attachment": {
                        "contentType": "text/plain",
                        "data": base64.b64encode(note.encode()).decode(),
                    }
                }
            ],
        }
    )
    return {"resourceType": "Bundle", "type": "transaction", "entry": b.entries}


def generate(n: int, seed: int = 42, today: date | None = None) -> list[dict[str, Any]]:
    """``n`` transaction Bundles, one per patient (reference data: :func:`reference_bundle`)."""
    today = today or date(2026, 12, 1)
    rng = random.Random(seed)
    return [patient_bundle(i + 1, rng, today) for i in range(n)]
