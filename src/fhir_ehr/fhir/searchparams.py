"""Search parameter definitions and extraction of index rows from a resource."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from fhir_ehr.fhir.util import fold, parse_instant, split_reference

MIN_DT = datetime(1, 1, 1)
MAX_DT = datetime(9999, 12, 31, 23, 59, 59)


@dataclass(frozen=True)
class Param:
    name: str
    type: str  # token | string | date | reference | quantity | number | uri
    paths: tuple[str, ...]
    targets: tuple[str, ...] = ()
    description: str = ""
    aliases: tuple[str, ...] = field(default=())


def P(name: str, type_: str, *paths: str, targets: tuple[str, ...] = ()) -> Param:
    return Param(name, type_, paths, targets)


_PATIENT = ("Patient",)

SEARCH_PARAMS: dict[str, list[Param]] = {
    "Patient": [
        P("identifier", "token", "identifier"),
        P("family", "string", "name.family"),
        P("given", "string", "name.given"),
        P("name", "string", "name"),
        P("birthdate", "date", "birthDate"),
        P("gender", "token", "gender"),
        P("active", "token", "active"),
        P("telecom", "token", "telecom"),
        P("address-city", "string", "address.city"),
        P("address-country", "string", "address.country"),
        P("organization", "reference", "managingOrganization", targets=("Organization",)),
        P(
            "general-practitioner",
            "reference",
            "generalPractitioner",
            targets=("Practitioner", "Organization"),
        ),
    ],
    "Practitioner": [
        P("identifier", "token", "identifier"),
        P("family", "string", "name.family"),
        P("given", "string", "name.given"),
        P("name", "string", "name"),
        P("active", "token", "active"),
    ],
    "Organization": [
        P("identifier", "token", "identifier"),
        P("name", "string", "name", "alias"),
        P("active", "token", "active"),
        P("type", "token", "type"),
        P("partof", "reference", "partOf", targets=("Organization",)),
    ],
    "Encounter": [
        P("identifier", "token", "identifier"),
        P("status", "token", "status"),
        P("class", "token", "class"),
        P("type", "token", "type"),
        P("date", "date", "period"),
        P("subject", "reference", "subject", targets=_PATIENT),
        P("patient", "reference", "subject", targets=_PATIENT),
        P("participant", "reference", "participant.individual", targets=("Practitioner",)),
        P("reason-code", "token", "reasonCode"),
        P("service-provider", "reference", "serviceProvider", targets=("Organization",)),
    ],
    "Condition": [
        P("identifier", "token", "identifier"),
        P("code", "token", "code"),
        P("clinical-status", "token", "clinicalStatus"),
        P("verification-status", "token", "verificationStatus"),
        P("category", "token", "category"),
        P("severity", "token", "severity"),
        P("subject", "reference", "subject", targets=_PATIENT),
        P("patient", "reference", "subject", targets=_PATIENT),
        P("encounter", "reference", "encounter", targets=("Encounter",)),
        P("onset-date", "date", "onset[x]"),
        P("recorded-date", "date", "recordedDate"),
        P("asserter", "reference", "asserter", targets=("Practitioner", "Patient")),
    ],
    "Observation": [
        P("identifier", "token", "identifier"),
        P("status", "token", "status"),
        P("code", "token", "code"),
        P("category", "token", "category"),
        P("subject", "reference", "subject", targets=_PATIENT),
        P("patient", "reference", "subject", targets=_PATIENT),
        P("encounter", "reference", "encounter", targets=("Encounter",)),
        P("date", "date", "effective[x]", "issued"),
        P("performer", "reference", "performer", targets=("Practitioner", "Organization")),
        P("value-quantity", "quantity", "value[x]", "component.value[x]"),
        P("value-concept", "token", "value[x]", "component.value[x]"),
        P("value-string", "string", "value[x]"),
        P("component-code", "token", "component.code"),
        P("data-absent-reason", "token", "dataAbsentReason"),
        P("derived-from", "reference", "derivedFrom"),
        P("has-member", "reference", "hasMember"),
    ],
    "AllergyIntolerance": [
        P("identifier", "token", "identifier"),
        P("code", "token", "code", "reaction.substance"),
        P("clinical-status", "token", "clinicalStatus"),
        P("verification-status", "token", "verificationStatus"),
        P("type", "token", "type"),
        P("category", "token", "category"),
        P("criticality", "token", "criticality"),
        P("patient", "reference", "patient", targets=_PATIENT),
        P("date", "date", "recordedDate"),
        P("manifestation", "token", "reaction.manifestation"),
    ],
    "MedicationRequest": [
        P("identifier", "token", "identifier"),
        P("status", "token", "status"),
        P("intent", "token", "intent"),
        P("code", "token", "medication[x]"),
        P("subject", "reference", "subject", targets=_PATIENT),
        P("patient", "reference", "subject", targets=_PATIENT),
        P("encounter", "reference", "encounter", targets=("Encounter",)),
        P("authoredon", "date", "authoredOn"),
        P("requester", "reference", "requester", targets=("Practitioner", "Organization")),
    ],
    "MedicationStatement": [
        P("identifier", "token", "identifier"),
        P("status", "token", "status"),
        P("code", "token", "medication[x]"),
        P("subject", "reference", "subject", targets=_PATIENT),
        P("patient", "reference", "subject", targets=_PATIENT),
        P("effective", "date", "effective[x]"),
        P("source", "reference", "informationSource"),
    ],
    "Immunization": [
        P("identifier", "token", "identifier"),
        P("status", "token", "status"),
        P("vaccine-code", "token", "vaccineCode"),
        P("patient", "reference", "patient", targets=_PATIENT),
        P("date", "date", "occurrence[x]"),
        P("lot-number", "string", "lotNumber"),
    ],
    "Procedure": [
        P("identifier", "token", "identifier"),
        P("status", "token", "status"),
        P("code", "token", "code"),
        P("subject", "reference", "subject", targets=_PATIENT),
        P("patient", "reference", "subject", targets=_PATIENT),
        P("encounter", "reference", "encounter", targets=("Encounter",)),
        P("date", "date", "performed[x]"),
        P("performer", "reference", "performer.actor"),
    ],
    "DiagnosticReport": [
        P("identifier", "token", "identifier"),
        P("status", "token", "status"),
        P("code", "token", "code"),
        P("category", "token", "category"),
        P("subject", "reference", "subject", targets=_PATIENT),
        P("patient", "reference", "subject", targets=_PATIENT),
        P("encounter", "reference", "encounter", targets=("Encounter",)),
        P("date", "date", "effective[x]", "issued"),
        P("result", "reference", "result", targets=("Observation",)),
        P("performer", "reference", "performer"),
    ],
    "DocumentReference": [
        P("identifier", "token", "identifier"),
        P("status", "token", "status"),
        P("type", "token", "type"),
        P("category", "token", "category"),
        P("subject", "reference", "subject", targets=_PATIENT),
        P("patient", "reference", "subject", targets=_PATIENT),
        P("date", "date", "date"),
        P("author", "reference", "author"),
        P("encounter", "reference", "context.encounter"),
    ],
    "Consent": [
        P("identifier", "token", "identifier"),
        P("status", "token", "status"),
        P("patient", "reference", "patient", targets=_PATIENT),
        P("scope", "token", "scope"),
        P("category", "token", "category"),
        P("actor", "reference", "provision.actor.reference"),
        P("period", "date", "provision.period"),
    ],
    "Provenance": [
        P("target", "reference", "target"),
        P("agent", "reference", "agent.who"),
        P("recorded", "date", "recorded"),
        P("patient", "reference", "target"),
    ],
    "AuditEvent": [
        P("date", "date", "recorded"),
        P("action", "token", "action"),
        P("outcome", "token", "outcome"),
        P("subtype", "token", "subtype"),
        P("agent", "reference", "agent.who"),
        P("entity", "reference", "entity.what"),
        P("patient", "reference", "entity.what"),
        P("purpose", "token", "purposeOfEvent"),
    ],
}

COMMON_PARAMS = (
    "_id",
    "_lastUpdated",
    "_count",
    "_offset",
    "_sort",
    "_include",
    "_revinclude",
    "_summary",
    "_total",
    "_elements",
    "_format",
    "_pretty",
    "_has",
    "_type",
    "_since",
    "_at",
)


def params_for(rtype: str) -> dict[str, Param]:
    return {p.name: p for p in SEARCH_PARAMS.get(rtype, [])}


# --------------------------------------------------------------------------------------
# value extraction
# --------------------------------------------------------------------------------------


def _get_path(node: Any, path: str) -> list[Any]:
    cur = [node]
    for part in path.split("."):
        nxt: list[Any] = []
        choice = part.endswith("[x]")
        base = part[:-3] if choice else part
        for n in cur:
            if not isinstance(n, dict):
                continue
            if choice:
                for key, val in n.items():
                    if key.startswith(base) and len(key) > len(base) and key[len(base)].isupper():
                        nxt.extend(val if isinstance(val, list) else [val])
            elif part in n:
                val = n[part]
                nxt.extend(val if isinstance(val, list) else [val])
        cur = nxt
    return cur


def _choice_key(node: Any, path: str) -> list[tuple[str, Any]]:
    """Like _get_path but returns (json-key, value) for the last segment (type hints)."""
    parent_path, _, last = path.rpartition(".")
    parents = _get_path(node, parent_path) if parent_path else [node]
    out: list[tuple[str, Any]] = []
    base = last[:-3] if last.endswith("[x]") else last
    for p in parents:
        if not isinstance(p, dict):
            continue
        for key, val in p.items():
            if key == base or (
                last.endswith("[x]")
                and key.startswith(base)
                and len(key) > len(base)
                and key[len(base)].isupper()
            ):
                for v in val if isinstance(val, list) else [val]:
                    out.append((key, v))
    return out


@dataclass
class IndexEntry:
    param: str
    system: str | None = None
    code: str | None = None
    text: str | None = None
    date_low: datetime | None = None
    date_high: datetime | None = None
    num: float | None = None
    ref_type: str | None = None
    ref_id: str | None = None


def date_range(value: str) -> tuple[datetime, datetime]:
    """Inclusive range implied by a (possibly partial) FHIR date/dateTime."""
    v = value.strip()
    from calendar import monthrange
    from datetime import timedelta

    if len(v) == 4:
        y = int(v)
        return datetime(y, 1, 1), datetime(y, 12, 31, 23, 59, 59, 999999)
    if len(v) == 7:
        y, m = int(v[:4]), int(v[5:7])
        return datetime(y, m, 1), datetime(y, m, monthrange(y, m)[1], 23, 59, 59, 999999)
    if len(v) == 10:
        d = parse_instant(v)
        return d, d + timedelta(days=1) - timedelta(microseconds=1)
    d = parse_instant(v)
    if "." in v.split("T")[-1]:  # sub-second precision: a point in time
        return d, d
    return d, d + timedelta(seconds=1) - timedelta(microseconds=1)


def _tokens(node: Any) -> list[IndexEntry]:
    out: list[IndexEntry] = []
    if isinstance(node, bool):
        out.append(IndexEntry("", code="true" if node else "false"))
    elif isinstance(node, str):
        out.append(IndexEntry("", code=node))
    elif isinstance(node, dict):
        if "coding" in node or ("text" in node and len(node) <= 2 and "system" not in node):
            text = node.get("text")
            codings = node.get("coding", [])
            for c in codings:
                if c.get("code") or c.get("display"):
                    out.append(
                        IndexEntry("", c.get("system"), c.get("code"), c.get("display") or text)
                    )
            if (text and not codings) or text:
                out.append(IndexEntry("", text=text))
        elif "code" in node and "value" not in node:  # Coding / Quantity-as-token
            out.append(IndexEntry("", node.get("system"), node.get("code"), node.get("display")))
        elif "value" in node:  # Identifier / ContactPoint
            out.append(IndexEntry("", node.get("system"), str(node["value"]), None))
    return out


def _strings(node: Any) -> list[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        vals: list[str] = []
        if "family" in node or "given" in node:  # HumanName
            vals += [node["family"]] if node.get("family") else []
            vals += [g for g in node.get("given", []) if g]
            vals += [p for p in node.get("prefix", []) if p]
            vals += [s for s in node.get("suffix", []) if s]
            if node.get("text"):
                vals.append(node["text"])
        else:  # Address and others
            for k in ("text", "city", "district", "state", "postalCode", "country"):
                if isinstance(node.get(k), str):
                    vals.append(node[k])
            vals += [x for x in node.get("line", []) if isinstance(x, str)]
        return vals
    return []


def extract(rtype: str, resource: dict[str, Any]) -> list[IndexEntry]:
    """Compute every index entry for a resource (plus ``_id`` and ``_lastUpdated``)."""
    entries: list[IndexEntry] = []
    for p in SEARCH_PARAMS.get(rtype, []):
        for path in p.paths:
            if p.type == "date":
                for _key, val in _choice_key(resource, path):
                    e = _date_entry(p.name, val)
                    if e:
                        entries.append(e)
                continue
            if p.type == "token" and path.endswith("[x]"):
                values = [
                    v
                    for k, v in _choice_key(resource, path)
                    if k.endswith(("CodeableConcept", "Coding", "Code", "Boolean"))
                ]
            else:
                values = _get_path(resource, path)
            for val in values:
                if p.type == "token":
                    for e in _tokens(val):
                        e.param = p.name
                        entries.append(e)
                elif p.type == "string":
                    for s in _strings(val):
                        entries.append(IndexEntry(p.name, text=s))
                elif p.type == "reference":
                    ref = val.get("reference") if isinstance(val, dict) else None
                    if isinstance(ref, str):
                        sr = split_reference(ref)
                        if sr:
                            entries.append(IndexEntry(p.name, ref_type=sr[0], ref_id=sr[1]))
                elif p.type == "quantity":
                    if isinstance(val, dict) and isinstance(val.get("value"), int | float):
                        entries.append(
                            IndexEntry(
                                p.name,
                                val.get("system"),
                                val.get("code"),
                                val.get("unit"),
                                num=float(val["value"]),
                            )
                        )
                elif p.type == "number" and isinstance(val, int | float):
                    entries.append(IndexEntry(p.name, num=float(val)))
    return entries


def _date_entry(name: str, val: Any) -> IndexEntry | None:
    try:
        if isinstance(val, str):
            low, high = date_range(val)
            return IndexEntry(name, date_low=low, date_high=high)
        if isinstance(val, dict) and ("start" in val or "end" in val):
            low = date_range(val["start"])[0] if val.get("start") else MIN_DT
            high = date_range(val["end"])[1] if val.get("end") else MAX_DT
            return IndexEntry(name, date_low=low, date_high=high)
    except (ValueError, OverflowError):
        return None
    return None


def normalise_text(s: str) -> str:
    return fold(s)
