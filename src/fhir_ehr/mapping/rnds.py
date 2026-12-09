"""Illustrative FHIR -> Brazilian RNDS-oriented mapping.

RNDS (Rede Nacional de Dados em Saúde) exchanges FHIR R4 resources that conform to the national
BR Core / RNDS profiles. This module shows the *mechanics* of such a mapping layer:

* check-digit validation of national identifiers (CPF, CNS) - invalid ids are rejected, never
  "fixed";
* identifier systems and profile URLs kept in one configurable table (``RNDS_URIS``);
* terminology re-coding (ICD-10 -> the national ICD-10 CodeSystem URI).

IMPORTANT: the URIs below follow the public RNDS/BR Core naming conventions at the time of
writing, but profile versions change. **Verify them against the current RNDS integration guide
before any real use**; this is a demonstration of the technique, not a certified connector.
Only fictional data is used in this repository.
"""

from __future__ import annotations

import copy
import re
from typing import Any

RNDS_URIS: dict[str, str] = {
    "cpf": "http://rnds.saude.gov.br/fhir/r4/NamingSystem/cpf",
    "cns": "http://rnds.saude.gov.br/fhir/r4/NamingSystem/cns",
    "cnes": "http://cnes.datasus.gov.br/id",
    "patient_profile": "http://www.saude.gov.br/fhir/r4/StructureDefinition/BRIndividuo-1.0",
    "practitioner_profile": "http://www.saude.gov.br/fhir/r4/StructureDefinition/BRProfissional-1.0",
    "organization_profile": "http://www.saude.gov.br/fhir/r4/StructureDefinition/BREstabelecimentoSaude-1.0",
    "icd10": "http://www.saude.gov.br/fhir/r4/CodeSystem/BRCID10",
}
WHO_ICD10 = "http://hl7.org/fhir/sid/icd-10"


class RndsMappingError(ValueError):
    pass


def valid_cpf(value: str) -> bool:
    d = re.sub(r"\D", "", value)
    if len(d) != 11 or len(set(d)) == 1:
        return False
    for n in (9, 10):
        total = sum(int(d[i]) * (n + 1 - i) for i in range(n))
        check = (total * 10) % 11 % 10
        if check != int(d[n]):
            return False
    return True


def valid_cns(value: str) -> bool:
    d = re.sub(r"\D", "", value)
    if len(d) != 15:
        return False
    if d[0] in "12":
        pis = d[:11]
        total = sum(int(c) * (15 - i) for i, c in enumerate(pis))
        rest = total % 11
        dv = 11 - rest if rest else 0
        if dv == 10:
            total += 2
            dv = 11 - (total % 11)
            res = pis + "001" + str(dv)
        else:
            res = pis + "000" + str(dv)
        return res == d
    if d[0] in "789":
        return sum(int(c) * (15 - i) for i, c in enumerate(d)) % 11 == 0
    return False


def to_rnds_patient(
    patient: dict[str, Any], *, cpf: str | None = None, cns: str | None = None
) -> dict[str, Any]:
    """Return a copy of ``patient`` shaped for RNDS: national identifiers + profile claim."""
    if not cpf and not cns:
        raise RndsMappingError("RNDS requires at least a CPF or a CNS for the individual")
    out = copy.deepcopy(patient)
    idents = [
        i
        for i in out.get("identifier", [])
        if i.get("system") not in (RNDS_URIS["cpf"], RNDS_URIS["cns"])
    ]
    if cpf:
        if not valid_cpf(cpf):
            raise RndsMappingError("CPF check digits are invalid")
        idents.append(
            {"use": "official", "system": RNDS_URIS["cpf"], "value": re.sub(r"\D", "", cpf)}
        )
    if cns:
        if not valid_cns(cns):
            raise RndsMappingError("CNS check digits are invalid")
        idents.append(
            {"use": "official", "system": RNDS_URIS["cns"], "value": re.sub(r"\D", "", cns)}
        )
    out["identifier"] = idents
    meta = out.setdefault("meta", {})
    meta["profile"] = [RNDS_URIS["patient_profile"]]
    return out


def to_rnds_condition(condition: dict[str, Any]) -> dict[str, Any]:
    """Re-code WHO ICD-10 codings to the national CodeSystem URI (other codings are kept)."""
    out = copy.deepcopy(condition)
    for coding in out.get("code", {}).get("coding", []):
        if coding.get("system") == WHO_ICD10:
            coding["system"] = RNDS_URIS["icd10"]
    return out


def to_rnds_documents(
    docs: list[dict[str, Any]], identifiers: dict[str, dict[str, str]]
) -> list[dict[str, Any]]:
    """Map a patient's compartment. ``identifiers`` maps ``Patient/<id>`` -> {"cpf":..,"cns":..}
    (national ids live outside this store on purpose: the demo store never keeps them)."""
    out = []
    for d in docs:
        t = d["resourceType"]
        if t == "Patient":
            ids = identifiers.get(f"Patient/{d['id']}", {})
            out.append(to_rnds_patient(d, cpf=ids.get("cpf"), cns=ids.get("cns")))
        elif t == "Condition":
            out.append(to_rnds_condition(d))
        elif t in (
            "Practitioner",
            "Organization",
            "Observation",
            "Immunization",
            "AllergyIntolerance",
            "MedicationRequest",
            "Procedure",
            "Encounter",
        ):
            out.append(copy.deepcopy(d))
    return out
