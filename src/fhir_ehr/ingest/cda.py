"""HL7 CDA R2 / C-CDA documents (as used in the US, Canada, Australia, much of the EU, ...) to FHIR.

Meaning comes from codes (LOINC section codes, SNOMED/ICD/RxNorm/CVX values), never from the
display text, so documents in any language map the same way. Sections or entries that are not
understood are reported, never guessed.
"""

from __future__ import annotations

from typing import Any
from xml.etree.ElementTree import Element

from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException

from fhir_ehr.ingest.draft import Draft

NS = {"h": "urn:hl7-org:v3", "xsi": "http://www.w3.org/2001/XMLSchema-instance"}
XSI_TYPE = "{http://www.w3.org/2001/XMLSchema-instance}type"

OID_SYSTEMS = {
    "2.16.840.1.113883.6.96": "http://snomed.info/sct",
    "2.16.840.1.113883.6.1": "http://loinc.org",
    "2.16.840.1.113883.6.3": "http://hl7.org/fhir/sid/icd-10",
    "2.16.840.1.113883.6.90": "http://hl7.org/fhir/sid/icd-10-cm",
    "2.16.840.1.113883.6.88": "http://www.nlm.nih.gov/research/umls/rxnorm",
    "2.16.840.1.113883.12.292": "http://hl7.org/fhir/sid/cvx",
    "2.16.840.1.113883.6.73": "http://www.whocc.no/atc",
    "2.16.840.1.113883.6.8": "http://unitsofmeasure.org",
    "2.16.840.1.113883.6.69": "http://hl7.org/fhir/sid/ndc",
}
GENDER = {"M": "male", "F": "female", "UN": "other", "U": "unknown"}
SECTIONS = {
    "11450-4": "problems",
    "48765-2": "allergies",
    "10160-0": "medications",
    "11369-6": "immunizations",
    "30954-2": "results",
    "8716-3": "vitals",
    "47519-4": "procedures",
    "29545-1": "vitals",
}


class CdaError(ValueError):
    pass


def _q(path: str) -> str:
    return "/".join(f"h:{p}" if p and not p.startswith(("@", ".")) else p for p in path.split("/"))


def _find(el: Element, path: str) -> Element | None:
    return el.find(_q(path), NS)


def _all(el: Element, path: str) -> list[Element]:
    return el.findall(_q(path), NS)


def ts(value: str | None) -> str | None:
    """HL7 TS (``YYYYMMDD[HHMM[SS]][+ZZZZ]``) to a FHIR date / dateTime."""
    if not value or len(value) < 4 or not value[:4].isdigit():
        return None
    base = value.split("+")[0].split("-")[0] if len(value) > 8 else value
    y, m, d = value[:4], value[4:6] or None, value[6:8] or None
    date = "-".join(p for p in (y, m, d) if p)
    if len(base) >= 12 and ("+" in value[8:] or "-" in value[8:]):
        tz = value[len(base) :]
        tz = f"{tz[:3]}:{tz[3:5]}" if len(tz) >= 5 else "Z"
        sec = base[12:14] or "00"
        return f"{date}T{base[8:10]}:{base[10:12]}:{sec}{tz}"
    return date


def coding(el: Element | None) -> dict[str, Any] | None:
    """A CD/CE element (and its translations) as a CodeableConcept."""
    if el is None or el.get("nullFlavor"):
        return None
    codings = []
    for c in [el, *_all(el, "translation")]:
        code, oid = c.get("code"), c.get("codeSystem")
        if code and oid:
            item: dict[str, Any] = {"system": OID_SYSTEMS.get(oid, f"urn:oid:{oid}"), "code": code}
            if c.get("displayName"):
                item["display"] = c.get("displayName")
            codings.append(item)
    text = None
    ot = _find(el, "originalText")
    if ot is not None and "".join(ot.itertext()).strip():
        text = " ".join("".join(ot.itertext()).split())
    text = text or el.get("displayName")
    if not codings and not text:
        return None
    cc: dict[str, Any] = {}
    if codings:
        cc["coding"] = codings
    if text:
        cc["text"] = text
    return cc


def _period(parent: Element) -> dict[str, str] | None:
    et = _find(parent, "effectiveTime")
    if et is None:
        return None
    out = {}
    low, high = _find(et, "low"), _find(et, "high")
    if low is not None and ts(low.get("value")):
        out["start"] = ts(low.get("value")) or ""
    if high is not None and ts(high.get("value")):
        out["end"] = ts(high.get("value")) or ""
    if not out and ts(et.get("value")):
        out["start"] = ts(et.get("value")) or ""
    return out or None


def _name(role: Element) -> list[dict[str, Any]]:
    out = []
    for n in _all(role, "patient/name"):
        family = [f.text for f in _all(n, "family") if f.text]
        given = [g.text for g in _all(n, "given") if g.text]
        if family or given:
            out.append({**({"family": family[0]} if family else {}), "given": given})
    return out


def _patient(root: Element, warnings: list[str]) -> dict[str, Any]:
    role = _find(root, "recordTarget/patientRole")
    if role is None:
        raise CdaError("CDA has no recordTarget/patientRole")
    p: dict[str, Any] = {"resourceType": "Patient"}
    ids = [
        {"system": f"urn:oid:{i.get('root')}", "value": i.get("extension")}
        for i in _all(role, "id")
        if i.get("extension") and i.get("root")
    ]
    if ids:
        p["identifier"] = ids
    if names := _name(role):
        p["name"] = names
    pat = _find(role, "patient")
    if pat is not None:
        g = _find(pat, "administrativeGenderCode")
        if g is not None and g.get("code"):
            p["gender"] = GENDER.get(g.get("code", ""), "unknown")
        b = _find(pat, "birthTime")
        if b is not None and ts(b.get("value")):
            p["birthDate"] = (ts(b.get("value")) or "")[:10]
    telecom = [
        {
            "value": t.get("value", "").split(":", 1)[-1],
            "system": "phone" if "tel" in t.get("value", "") else "email",
        }
        for t in _all(role, "telecom")
        if t.get("value")
    ]
    if telecom:
        p["telecom"] = telecom
    if "name" not in p:
        warnings.append("Patient has no name in the document")
    return p


def _obs_value(obs: Element) -> dict[str, Any]:
    v = _find(obs, "value")
    if v is None:
        return {}
    kind = (v.get(XSI_TYPE) or "").split(":")[-1]
    if kind in ("PQ", "") and v.get("value"):
        try:
            num = float(v.get("value", ""))
        except ValueError:
            return {}
        q: dict[str, Any] = {"value": num}
        if v.get("unit"):
            q.update(
                {
                    "unit": v.get("unit"),
                    "system": "http://unitsofmeasure.org",
                    "code": v.get("unit"),
                }
            )
        return {"valueQuantity": q}
    if kind in ("CD", "CE", "CV"):
        cc = coding(v)
        return {"valueCodeableConcept": cc} if cc else {}
    if kind in ("ST", "ED") and "".join(v.itertext()).strip():
        return {"valueString": "".join(v.itertext()).strip()}
    return {}


def _consumable_code(el: Element) -> dict[str, Any] | None:
    return coding(_find(el, "consumable/manufacturedProduct/manufacturedMaterial/code"))


def _section_entries(
    kind: str, section: Element, draft: Draft, patient: str, warnings: list[str]
) -> int:
    n = 0
    pat = {"reference": patient}
    if kind == "problems":
        for o in section.iter(f"{{{NS['h']}}}observation"):
            cc = coding(_find(o, "value"))
            if cc is None:
                continue
            period: dict[str, str] = _period(o) or {}
            res: dict[str, Any] = {
                "resourceType": "Condition",
                "clinicalStatus": {
                    "coding": [
                        {
                            "system": "http://terminology.hl7.org/CodeSystem/condition-clinical",
                            "code": "resolved" if "end" in period else "active",
                        }
                    ]
                },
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
            if "start" in period:
                res["onsetDateTime"] = period["start"]
            draft.add(res)
            n += 1
    elif kind == "allergies":
        for o in section.iter(f"{{{NS['h']}}}observation"):
            cc = coding(_find(o, "participant/participantRole/playingEntity/code"))
            if cc is None:
                continue
            draft.add(
                {
                    "resourceType": "AllergyIntolerance",
                    "clinicalStatus": {
                        "coding": [
                            {
                                "system": "http://terminology.hl7.org/CodeSystem/allergyintolerance-clinical",
                                "code": "active",
                            }
                        ]
                    },
                    "code": cc,
                    "patient": pat,
                }
            )
            n += 1
    elif kind == "medications":
        for s in section.iter(f"{{{NS['h']}}}substanceAdministration"):
            cc = _consumable_code(s)
            if cc is None:
                continue
            res = {
                "resourceType": "MedicationStatement",
                "status": "active" if s.get("negationInd") != "true" else "not-taken",
                "medicationCodeableConcept": cc,
                "subject": pat,
            }
            if eff := _period(s):
                res["effectivePeriod"] = eff
            draft.add(res)
            n += 1
    elif kind == "immunizations":
        for s in section.iter(f"{{{NS['h']}}}substanceAdministration"):
            cc = _consumable_code(s)
            when = (_period(s) or {}).get("start")
            if cc is None or when is None:
                warnings.append("An immunization entry without vaccine code or date was skipped")
                continue
            draft.add(
                {
                    "resourceType": "Immunization",
                    "status": "not-done" if s.get("negationInd") == "true" else "completed",
                    "vaccineCode": cc,
                    "patient": pat,
                    "occurrenceDateTime": when,
                }
            )
            n += 1
    elif kind in ("results", "vitals"):
        cat = "vital-signs" if kind == "vitals" else "laboratory"
        for o in section.iter(f"{{{NS['h']}}}observation"):
            cc = coding(_find(o, "code"))
            value = _obs_value(o)
            if cc is None or not value:
                if cc is not None:
                    warnings.append("A result without a usable value was skipped")
                continue
            res = {
                "resourceType": "Observation",
                "status": "final",
                "category": [
                    {
                        "coding": [
                            {
                                "system": "http://terminology.hl7.org/CodeSystem/observation-category",
                                "code": cat,
                            }
                        ]
                    }
                ],
                "code": cc,
                "subject": pat,
                **value,
            }
            if when := (_period(o) or {}).get("start"):
                res["effectiveDateTime"] = when
            draft.add(res)
            n += 1
    elif kind == "procedures":
        for p in section.iter(f"{{{NS['h']}}}procedure"):
            cc = coding(_find(p, "code"))
            if cc is None:
                continue
            res = {"resourceType": "Procedure", "status": "completed", "code": cc, "subject": pat}
            if when := (_period(p) or {}).get("start"):
                res["performedDateTime"] = when
            draft.add(res)
            n += 1
    return n


def convert(data: bytes, draft: Draft) -> list[str]:
    warnings: list[str] = []
    try:
        root = SafeET.fromstring(data)
    except DefusedXmlException as exc:
        raise CdaError(f"XML rejected for safety: {exc}") from exc
    except SafeET.ParseError as exc:
        raise CdaError(f"Not well-formed XML: {exc}") from exc
    patient = _patient(root, warnings)
    ids = patient.get("identifier")
    cond = f"identifier={ids[0]['system']}|{ids[0]['value']}" if ids else None
    pref = draft.add(patient, if_none_exist=cond)
    total = 0
    for section in root.iter(f"{{{NS['h']}}}section"):
        code = _find(section, "code")
        kind = SECTIONS.get(code.get("code", "") if code is not None else "")
        if kind is None:
            title = _find(section, "title")
            if title is not None and title.text:
                warnings.append(f"Section not mapped: {title.text.strip()[:60]}")
            continue
        total += _section_entries(kind, section, draft, pref, warnings)
    if total == 0:
        warnings.append("No clinical entries were recognised (narrative-only document?)")
    return warnings
