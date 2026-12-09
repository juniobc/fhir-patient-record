"""What the assistant can do. Each action runs inside one authorised, audited request."""

from __future__ import annotations

from typing import Any

from fhir_ehr.deid.anonymize import Deidentifier
from fhir_ehr.deid.llm_guard import LLMGateway, PrivacyViolation
from fhir_ehr.ips import build_ips, label
from fhir_ehr.service import FhirService
from fhir_ehr.terminology import data as tdata

MAX_CHOICES = 6


def display_name(patient: dict[str, Any]) -> str:
    names = patient.get("name") or []
    if not names:
        return f"Patient/{patient.get('id', '?')}"
    n = names[0]
    return " ".join([*n.get("given", []), n.get("family", "")]).strip() or "(no name)"


def patient_card(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": p["id"],
        "name": display_name(p),
        "gender": p.get("gender"),
        "birthDate": p.get("birthDate"),
    }


def find_patients(
    svc: FhirService, name: str | None, count: int = 10
) -> tuple[list[dict[str, Any]], int]:
    pairs = [("_count", str(count)), ("_total", "accurate"), ("_sort", "family")]
    # one ``name`` parameter per word: repeated parameters are ANDed, so "Ada Okafor" matches
    # given=Ada and family=Okafor
    pairs.extend(("name", word) for word in (name or "").split())
    bundle = svc.search("Patient", pairs)
    found = [
        e["resource"] for e in bundle.get("entry", []) if e["resource"]["resourceType"] == "Patient"
    ]
    return found, int(bundle.get("total", len(found)))


def count_patients(svc: FhirService) -> int:
    bundle = svc.search("Patient", [("_summary", "count")])
    return int(bundle.get("total", 0))


def summary_card(svc: FhirService, pid: str, base_url: str) -> dict[str, Any]:
    docs = svc.compartment_documents(pid, "summary")
    ips = build_ips(docs, pid, base_url)
    by_id = {(d["resourceType"], d["id"]): d for d in docs}
    sections = []
    for sec in ips["entry"][0]["resource"].get("section", []):
        items = []
        for e in sec.get("entry", []):
            # section references are absolute URLs (.../Type/id) or relative (Type/id)
            rtype, rid = e["reference"].rsplit("/", 2)[-2:]
            res = by_id.get((rtype, rid))
            if res is not None:
                items.append(label(res))
        sections.append({"title": sec.get("title", ""), "items": items, "empty": not items})
    return {"type": "summary", "sections": sections}


def everything_card(svc: FhirService, pid: str) -> dict[str, Any]:
    docs = svc.compartment_documents(pid, "everything")
    counts: dict[str, int] = {}
    for d in docs:
        counts[d["resourceType"]] = counts.get(d["resourceType"], 0) + 1
    return {"type": "counts", "counts": dict(sorted(counts.items(), key=lambda kv: -kv[1]))}


def deidentify_card(svc: FhirService, pid: str, mode: str, key: bytes) -> dict[str, Any]:
    docs = svc.compartment_documents(pid, "deidentify")
    out = Deidentifier(key, mode).deidentify_documents(docs, pid)  # type: ignore[arg-type]
    patient = next((r for r in out if r["resourceType"] == "Patient"), {})
    return {
        "type": "deid",
        "mode": mode,
        "resources": len(out),
        "patient": {
            "id": patient.get("id"),
            "name": patient.get("name"),
            "birthDate": patient.get("birthDate"),
        },
        "bundle": {
            "resourceType": "Bundle",
            "type": "collection",
            "entry": [{"resource": r} for r in out],
        },
    }


def lookup_code(code: str) -> list[dict[str, str]]:
    hits = []
    for system, codes in tdata.CODE_SYSTEMS.items():
        if code in codes:
            hits.append({"system": system, "code": code, "display": codes[code]})
        elif code.upper() in codes:
            hits.append({"system": system, "code": code.upper(), "display": codes[code.upper()]})
    return hits


def ask_card(svc: FhirService, pid: str, question: str, gateway: LLMGateway) -> dict[str, Any]:
    docs = svc.compartment_documents(
        pid, "summary"
    )  # the gateway de-identifies before any model call
    try:
        return {"type": "text", "text": gateway.ask(question, docs, pid)}
    except PrivacyViolation as exc:
        return {"type": "blocked", "text": str(exc)}
