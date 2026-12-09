"""International Patient Summary (IPS) document generation.

Builds a ``Bundle`` of ``type=document`` whose first entry is an IPS ``Composition`` with the
sections IPS requires (problems, allergies, medications) plus the recommended immunisations,
results, procedures and vital signs. Empty required sections carry ``emptyReason``.

The output claims the IPS profile canonical URLs on the Bundle and Composition. Full profile
validation needs the IPS implementation guide package and the HL7 validator (see the optional
``contract`` tests and the CI job); the structure is also checked with ``fhir.resources``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from html import escape
from typing import Any

from fhir_ehr.fhir.util import fhir_instant, split_reference, walk_references
from fhir_ehr.terminology import service as terminology

IPS = "http://hl7.org/fhir/uv/ips/StructureDefinition"
LOINC = "http://loinc.org"

_NOT_INCLUDED = {"entered-in-error", "refuted"}


def _codes(cc: Any) -> set[str]:
    out: set[str] = set()
    if isinstance(cc, dict):
        out |= {c.get("code", "") for c in cc.get("coding", [])}
    return out


def label(resource: dict[str, Any]) -> str:
    """Human-readable one-liner used in narratives."""
    rtype = resource["resourceType"]
    text: str | None
    cc = (
        resource.get("code")
        or resource.get("vaccineCode")
        or resource.get("medicationCodeableConcept")
        or resource.get("type")
    )
    if rtype == "DiagnosticReport":
        cc = resource.get("code")
    text = None
    if isinstance(cc, dict):
        codings = cc.get("coding", [])
        text = cc.get("text") or next((c.get("display") for c in codings if c.get("display")), None)
        text = text or next(
            (
                terminology.lookup(c.get("system", ""), c.get("code", ""))
                for c in codings
                if c.get("code")
            ),
            None,
        )
        text = text or next((c.get("code") for c in codings if c.get("code")), None)
    text = text or rtype
    if rtype == "Observation":
        if "valueQuantity" in resource:
            q = resource["valueQuantity"]
            text += f": {q.get('value')} {q.get('unit', q.get('code', ''))}".rstrip()
        elif "valueCodeableConcept" in resource:
            text += f": {resource['valueCodeableConcept'].get('text', '')}"
        elif resource.get("component"):
            parts = []
            for c in resource["component"]:
                q = c.get("valueQuantity", {})
                parts.append(f"{q.get('value')} {q.get('unit', '')}".strip())
            text += ": " + " / ".join(parts)
        when = resource.get("effectiveDateTime", "")[:10]
        if when:
            text += f" ({when})"
    elif rtype == "Immunization":
        text += f" ({resource.get('occurrenceDateTime', '')[:10]})".replace(" ()", "")
    elif rtype in ("Condition", "AllergyIntolerance"):
        status = next(iter(_codes(resource.get("clinicalStatus"))), None)
        if status:
            text += f" [{status}]"
    return text


def _narrative(title: str, items: list[dict[str, Any]], empty_text: str) -> dict[str, str]:
    if items:
        lis = "".join(f"<li>{escape(label(r))}</li>" for r in items)
        body = f"<ul>{lis}</ul>"
    else:
        body = f"<p>{escape(empty_text)}</p>"
    return {
        "status": "generated",
        "div": f'<div xmlns="http://www.w3.org/1999/xhtml"><h5>{escape(title)}</h5>{body}</div>',
    }


def _section(
    code: str,
    display: str,
    title: str,
    items: list[dict[str, Any]],
    *,
    required: bool,
    empty_text: str,
    base_url: str,
) -> dict[str, Any] | None:
    if not items and not required:
        return None
    sec: dict[str, Any] = {
        "title": title,
        "code": {"coding": [{"system": LOINC, "code": code, "display": display}]},
        "text": _narrative(title, items, empty_text),
    }
    if items:
        sec["entry"] = [{"reference": f"{base_url}/{r['resourceType']}/{r['id']}"} for r in items]
    else:
        sec["emptyReason"] = {
            "coding": [
                {
                    "system": "http://terminology.hl7.org/CodeSystem/list-empty-reason",
                    "code": "unavailable",
                }
            ]
        }
    return sec


def _has_category(r: dict[str, Any], code: str) -> bool:
    return any(code in _codes(cc) for cc in r.get("category", []))


def _status_codes(r: dict[str, Any], field: str) -> set[str]:
    return _codes(r.get(field))


def build_ips(
    docs: list[dict[str, Any]], patient_id: str, base_url: str, *, now: datetime | None = None
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    by_type: dict[str, list[dict[str, Any]]] = {}
    for d in docs:
        by_type.setdefault(d["resourceType"], []).append(d)
    patient = next(d for d in by_type.get("Patient", []) if d["id"] == patient_id)

    conditions = [
        c
        for c in by_type.get("Condition", [])
        if not _status_codes(c, "verificationStatus") & _NOT_INCLUDED
    ]
    allergies = [
        a
        for a in by_type.get("AllergyIntolerance", [])
        if not _status_codes(a, "verificationStatus") & _NOT_INCLUDED
    ]
    meds = [
        m for m in by_type.get("MedicationRequest", []) if m.get("status") in ("active", "on-hold")
    ]
    meds += [
        m
        for m in by_type.get("MedicationStatement", [])
        if m.get("status") in ("active", "intended", "on-hold")
    ]
    imms = [i for i in by_type.get("Immunization", []) if i.get("status") == "completed"]
    procs = [p for p in by_type.get("Procedure", []) if p.get("status") == "completed"]
    vitals = [
        o
        for o in by_type.get("Observation", [])
        if _has_category(o, "vital-signs") and o.get("status") != "entered-in-error"
    ]
    labs = [
        o
        for o in by_type.get("Observation", [])
        if _has_category(o, "laboratory") and o.get("status") != "entered-in-error"
    ]
    results = [*by_type.get("DiagnosticReport", []), *labs]

    sections = [
        s
        for s in (
            _section(
                "11450-4",
                "Problem list - Reported",
                "Active Problems",
                conditions,
                required=True,
                empty_text="No information about problems.",
                base_url=base_url,
            ),
            _section(
                "48765-2",
                "Allergies and adverse reactions Document",
                "Allergies and Intolerances",
                allergies,
                required=True,
                empty_text="No information about allergies.",
                base_url=base_url,
            ),
            _section(
                "10160-0",
                "History of Medication use Narrative",
                "Medication Summary",
                meds,
                required=True,
                empty_text="No information about medications.",
                base_url=base_url,
            ),
            _section(
                "11369-6",
                "History of Immunization note",
                "Immunizations",
                imms,
                required=False,
                empty_text="",
                base_url=base_url,
            ),
            _section(
                "30954-2",
                "Relevant diagnostic tests/laboratory data note",
                "Results",
                results,
                required=False,
                empty_text="",
                base_url=base_url,
            ),
            _section(
                "47519-4",
                "History of Procedures Document",
                "History of Procedures",
                procs,
                required=False,
                empty_text="",
                base_url=base_url,
            ),
            _section(
                "8716-3",
                "Vital signs note",
                "Vital Signs",
                vitals,
                required=False,
                empty_text="",
                base_url=base_url,
            ),
        )
        if s
    ]

    listed = {
        (r["resourceType"], r["id"]) for sec in sections for r in _section_resources(sec, docs)
    }
    # one-hop-at-a-time closure over references so the document is self-contained
    index = {
        (d["resourceType"], d["id"]): d
        for d in docs
        if d["resourceType"] not in ("Consent", "Provenance", "AuditEvent", "DocumentReference")
    }
    included: dict[tuple[str, str], dict[str, Any]] = {("Patient", patient_id): patient}
    frontier = [patient, *(index[k] for k in listed if k in index)]
    while frontier:
        res = frontier.pop()
        key = (res["resourceType"], res["id"])
        included.setdefault(key, res)
        for cont, k in walk_references(res):
            sr = split_reference(cont[k])
            if sr and sr in index and sr not in included:
                included[sr] = index[sr]
                frontier.append(index[sr])
    for key_ in listed:
        if key_ in index:
            included.setdefault(key_, index[key_])

    custodian = None
    mo = (patient.get("managingOrganization") or {}).get("reference")
    if mo:
        custodian = {"reference": mo}
    elif by_type.get("Organization"):
        custodian = {"reference": f"Organization/{by_type['Organization'][0]['id']}"}
    author = [{"reference": f"Practitioner/{p['id']}"} for p in by_type.get("Practitioner", [])[:1]]
    composition: dict[str, Any] = {
        "resourceType": "Composition",
        "id": str(uuid.uuid4()),
        "meta": {"profile": [f"{IPS}/Composition-uv-ips"]},
        "status": "final",
        "type": {
            "coding": [{"system": LOINC, "code": "60591-5", "display": "Patient summary Document"}]
        },
        "subject": {"reference": f"Patient/{patient_id}"},
        "date": fhir_instant(now),
        "author": author or [{"display": "fhir-patient-record (automated summary)"}],
        "title": "International Patient Summary",
        "confidentiality": "N",
        "attester": [],
        "section": sections,
    }
    composition.pop("attester")
    if custodian:
        composition["custodian"] = custodian
    composition["text"] = {
        "status": "generated",
        "div": '<div xmlns="http://www.w3.org/1999/xhtml"><p>International Patient '
        "Summary (synthetic data)</p></div>",
    }

    entries: list[dict[str, Any]] = [
        {"fullUrl": f"{base_url}/Composition/{composition['id']}", "resource": composition}
    ]
    entries.append({"fullUrl": f"{base_url}/Patient/{patient_id}", "resource": patient})
    for (rtype, rid), res in sorted(included.items()):
        if (rtype, rid) == ("Patient", patient_id):
            continue
        entries.append({"fullUrl": f"{base_url}/{rtype}/{rid}", "resource": res})
    # entries use absolute http fullUrls so the Composition's relative references resolve
    return {
        "resourceType": "Bundle",
        "meta": {"profile": [f"{IPS}/Bundle-uv-ips"]},
        "identifier": {"system": "urn:ietf:rfc:3986", "value": f"urn:uuid:{uuid.uuid4()}"},
        "type": "document",
        "timestamp": fhir_instant(now),
        "entry": entries,
    }


def _section_resources(section: dict[str, Any], docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    idx = {(d["resourceType"], d["id"]): d for d in docs}
    out = []
    for e in section.get("entry", []):
        sr = split_reference(e["reference"])
        if sr and sr in idx:
            out.append(idx[sr])
    return out
