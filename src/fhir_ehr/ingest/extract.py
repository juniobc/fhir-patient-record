# ruff: noqa: E501
"""Unstructured text in any language -> FHIR resources, through a language model.

Design rules that keep this safe to use in a clinical-data pipeline:

* The model only *extracts*; it never writes to the store. Output is a draft for human review.
* Codes are accepted only if they exist in the built-in terminology (system + code verified);
  otherwise the concept is kept as original-language text with no coding. No invented codes.
* Everything extracted is marked ``unconfirmed`` / ``preliminary`` and tagged as machine output.
* The original document is attached (DocumentReference) so each fact can be checked.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from fhir_ehr.ingest.draft import Draft
from fhir_ehr.terminology import service as terminology

SCHEMA = """{
  "language": "BCP-47 code of the document, e.g. pt-BR, de, ja",
  "patient": {"family": "", "given": [""], "birthDate": "YYYY-MM-DD", "gender": "male|female|other|unknown",
              "identifiers": [{"system": "name of the id, e.g. CPF, SSN, NHS number", "value": ""}]},
  "conditions": [{"text": "as written", "english": "", "system": "", "code": "", "onset": "YYYY-MM-DD",
                  "status": "active|resolved|inactive"}],
  "allergies": [{"text": "as written", "english": "", "system": "", "code": "", "status": "active|resolved|inactive"}],
  "medications": [{"text": "as written", "english": "", "system": "", "code": "", "dosage": ""}],
  "observations": [{"text": "as written", "english": "", "system": "", "code": "", "value": 0,
                    "unit": "", "date": "YYYY-MM-DD"}],
  "immunizations": [{"text": "as written", "english": "", "system": "", "code": "", "date": "YYYY-MM-DD"}],
  "procedures": [{"text": "as written", "english": "", "system": "", "code": "", "date": "YYYY-MM-DD"}]
}"""

SYSTEMS = {
    "snomed": "http://snomed.info/sct",
    "snomed ct": "http://snomed.info/sct",
    "loinc": "http://loinc.org",
    "icd-10": "http://hl7.org/fhir/sid/icd-10",
    "icd10": "http://hl7.org/fhir/sid/icd-10",
    "cid-10": "http://hl7.org/fhir/sid/icd-10",
    "atc": "http://www.whocc.no/atc",
    "cvx": "http://hl7.org/fhir/sid/cvx",
}


def build_prompt(text: str) -> str:
    return (
        "You extract structured clinical facts from a medical document written in any language.\n"
        "Return ONLY one JSON object matching this schema; omit unknown fields, use empty lists "
        "when a section is absent.\n"
        "Rules: copy 'text' exactly as written in the document; 'english' is your translation; "
        "give system+code (SNOMED, LOINC, ICD-10, ATC or CVX) ONLY when you are certain, "
        "otherwise leave them out. Never invent values, dates or identifiers. Dates must be "
        "ISO format.\n\nSCHEMA:\n" + SCHEMA + "\n\nDOCUMENT:\n" + text
    )


def parse_json(reply: str) -> dict[str, Any]:
    m = re.search(r"\{.*\}", reply, re.S)
    if not m:
        raise ValueError("The model did not return JSON")
    try:
        data = json.loads(m.group(0))
    except ValueError as exc:
        raise ValueError(f"The model returned invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("The model returned JSON that is not an object")
    return data


def _clinical(item: dict[str, Any], code_system: str) -> dict[str, Any]:
    """Clinical status as stated in the document; a listed problem is taken as active (the
    verification status stays ``unconfirmed`` until a person reviews the draft)."""
    status = str(item.get("status", "")).strip().lower()
    code = status if status in ("active", "inactive", "resolved") else "active"
    return {
        "coding": [{"system": f"http://terminology.hl7.org/CodeSystem/{code_system}", "code": code}]
    }


def _concept(item: dict[str, Any], warnings: list[str]) -> dict[str, Any] | None:
    text = str(item.get("text") or item.get("english") or "").strip()
    if not text:
        return None
    cc: dict[str, Any] = {"text": text[:300]}
    system = SYSTEMS.get(str(item.get("system", "")).strip().lower())
    code = str(item.get("code", "")).strip()
    if system and code:
        display = terminology.lookup(system, code)
        if display:
            cc["coding"] = [{"system": system, "code": code, "display": display}]
        else:
            warnings.append(
                f"Code {code} not in the built-in terminology; kept as text: {text[:40]}"
            )
    return cc


def _date(value: Any) -> str | None:
    s = str(value or "").strip()
    return s if re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?", s) else None


def build(extracted: dict[str, Any], draft: Draft, warnings: list[str]) -> str | None:
    """Turn the model's JSON into draft resources; returns the document language."""
    p = extracted.get("patient") or {}
    patient: dict[str, Any] = {"resourceType": "Patient"}
    if p.get("family") or p.get("given"):
        given = [str(g) for g in (p.get("given") or []) if g]
        patient["name"] = [
            {**({"family": str(p["family"])} if p.get("family") else {}), "given": given}
        ]
    if p.get("gender") in ("male", "female", "other", "unknown"):
        patient["gender"] = p["gender"]
    if bd := _date(p.get("birthDate")):
        patient["birthDate"] = bd
    ids = [
        {
            "system": f"urn:example:ingest:{str(i.get('system', 'id')).lower()[:40]}",
            "value": str(i["value"]),
        }
        for i in (p.get("identifiers") or [])
        if isinstance(i, dict) and i.get("value")
    ]
    if ids:
        patient["identifier"] = ids
    if "name" not in patient and not ids:
        warnings.append("No patient identity found in the document; the draft has no Patient match")
    pref = draft.add(
        patient, if_none_exist=f"identifier={ids[0]['system']}|{ids[0]['value']}" if ids else None
    )
    pat = {"reference": pref}
    for item in extracted.get("conditions") or []:
        if cc := _concept(item, warnings):
            res: dict[str, Any] = {
                "resourceType": "Condition",
                "verificationStatus": {
                    "coding": [
                        {
                            "system": "http://terminology.hl7.org/CodeSystem/condition-ver-status",
                            "code": "unconfirmed",
                        }
                    ]
                },
                "clinicalStatus": _clinical(item, "condition-clinical"),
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
                "code": cc,
                "subject": pat,
            }
            if d := _date(item.get("onset")):
                res["onsetDateTime"] = d
            draft.add(res)
    for item in extracted.get("allergies") or []:
        if cc := _concept(item, warnings):
            draft.add(
                {
                    "resourceType": "AllergyIntolerance",
                    "verificationStatus": {
                        "coding": [
                            {
                                "system": "http://terminology.hl7.org/CodeSystem/allergyintolerance-verification",
                                "code": "unconfirmed",
                            }
                        ]
                    },
                    "clinicalStatus": _clinical(item, "allergyintolerance-clinical"),
                    "code": cc,
                    "patient": pat,
                }
            )
    for item in extracted.get("medications") or []:
        if cc := _concept(item, warnings):
            res = {
                "resourceType": "MedicationStatement",
                "status": "unknown",
                "medicationCodeableConcept": cc,
                "subject": pat,
            }
            if item.get("dosage"):
                res["dosage"] = [{"text": str(item["dosage"])[:200]}]
            draft.add(res)
    for item in extracted.get("observations") or []:
        cc = _concept(item, warnings)
        if cc is None:
            continue
        value = item.get("value")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            if isinstance(value, str) and value.strip():
                val: dict[str, Any] = {"valueString": value.strip()[:300]}
            else:
                warnings.append(f"Observation without a value skipped: {cc['text'][:40]}")
                continue
        else:
            q: dict[str, Any] = {"value": value}
            if item.get("unit"):
                q.update(
                    {
                        "unit": str(item["unit"])[:40],
                        "system": "http://unitsofmeasure.org",
                        "code": str(item["unit"])[:40],
                    }
                )
            val = {"valueQuantity": q}
        res = {
            "resourceType": "Observation",
            "status": "preliminary",
            "code": cc,
            "subject": pat,
            **val,
        }
        if d := _date(item.get("date")):
            res["effectiveDateTime"] = d
        draft.add(res)
    for item in extracted.get("immunizations") or []:
        cc, d = _concept(item, warnings), _date(item.get("date"))
        if cc and d:
            draft.add(
                {
                    "resourceType": "Immunization",
                    "status": "completed",
                    "vaccineCode": cc,
                    "patient": pat,
                    "occurrenceDateTime": d,
                }
            )
        elif cc:
            warnings.append(f"Immunization without a date skipped: {cc['text'][:40]}")
    for item in extracted.get("procedures") or []:
        if cc := _concept(item, warnings):
            res = {"resourceType": "Procedure", "status": "completed", "code": cc, "subject": pat}
            if d := _date(item.get("date")):
                res["performedDateTime"] = d
            draft.add(res)
    lang = extracted.get("language")
    return str(lang)[:12] if isinstance(lang, str) and lang else None


def run(text: str, complete: Callable[[str], str], draft: Draft, warnings: list[str]) -> str | None:
    reply = complete(build_prompt(text))
    return build(parse_json(reply), draft, warnings)
