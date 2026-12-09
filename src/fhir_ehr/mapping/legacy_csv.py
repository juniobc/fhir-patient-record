"""Legacy semicolon-separated exports -> FHIR transaction Bundle.

Patients (``id;nome;sexo;nascimento;cidade``) and exams (``paciente_id;data;codigo;valor;unidade``)
as produced by a fictional legacy system (dates ``dd/mm/yyyy``, sex ``M/F``).
"""

from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Any

from fhir_ehr.mapping.concept_map import DEFAULT_LAB_MAP, ConceptMap

LEGACY_SYSTEM = "urn:example:legacy-patient-id"


def _date(v: str) -> str | None:
    try:
        return datetime.strptime(v.strip(), "%d/%m/%Y").date().isoformat()
    except ValueError:
        return None


def convert(
    patients_csv: str, exams_csv: str, lab_map: ConceptMap = DEFAULT_LAB_MAP
) -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []
    entries: list[dict[str, Any]] = []
    urn: dict[str, str] = {}
    for n, row in enumerate(csv.DictReader(io.StringIO(patients_csv), delimiter=";"), start=2):
        pid = (row.get("id") or "").strip()
        if not pid:
            warnings.append(f"patients line {n}: missing id, skipped")
            continue
        parts = (row.get("nome") or "").strip().split()
        patient: dict[str, Any] = {
            "resourceType": "Patient",
            "identifier": [{"system": LEGACY_SYSTEM, "value": pid}],
        }
        if parts:
            patient["name"] = [
                {"family": parts[-1], "given": parts[:-1]}
                if len(parts) > 1
                else {"family": parts[0]}
            ]
        sex = (row.get("sexo") or "").strip().upper()
        patient["gender"] = {"M": "male", "F": "female"}.get(sex, "unknown")
        if sex and sex not in ("M", "F"):
            warnings.append(f"patients line {n}: sexo '{sex}' mapped to unknown")
        bd = _date(row.get("nascimento") or "")
        if bd:
            patient["birthDate"] = bd
        elif row.get("nascimento"):
            warnings.append(f"patients line {n}: invalid date '{row['nascimento']}'")
        if (row.get("cidade") or "").strip():
            patient["address"] = [{"city": row["cidade"].strip()}]
        full = f"urn:uuid:legacy-{pid}"
        urn[pid] = full
        entries.append(
            {
                "fullUrl": full,
                "resource": patient,
                "request": {
                    "method": "POST",
                    "url": "Patient",
                    "ifNoneExist": f"identifier={LEGACY_SYSTEM}|{pid}",
                },
            }
        )
    for n, row in enumerate(csv.DictReader(io.StringIO(exams_csv), delimiter=";"), start=2):
        pid = (row.get("paciente_id") or "").strip()
        if pid not in urn:
            warnings.append(f"exams line {n}: unknown patient '{pid}', skipped")
            continue
        target = lab_map.translate("urn:example:legacy-lab", row.get("codigo") or "")
        date = _date(row.get("data") or "")
        try:
            value = float((row.get("valor") or "").replace(",", "."))
        except ValueError:
            warnings.append(f"exams line {n}: non-numeric value '{row.get('valor')}', skipped")
            continue
        if target is None:
            warnings.append(f"exams line {n}: code '{row.get('codigo')}' has no mapping, skipped")
            continue
        unit = (row.get("unidade") or "").strip() or target.unit or ""
        obs: dict[str, Any] = {
            "resourceType": "Observation",
            "status": "final",
            "code": {
                "coding": [
                    {"system": target.system, "code": target.code, "display": target.display}
                ]
            },
            "subject": {"reference": urn[pid]},
            "valueQuantity": {
                "value": value,
                "unit": unit,
                "system": "http://unitsofmeasure.org",
                "code": unit,
            },
        }
        if date:
            obs["effectiveDateTime"] = date
        entries.append({"resource": obs, "request": {"method": "POST", "url": "Observation"}})
    return {"resourceType": "Bundle", "type": "transaction", "entry": entries}, warnings
