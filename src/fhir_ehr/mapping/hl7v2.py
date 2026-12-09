"""Minimal HL7 v2.x -> FHIR R4 converter: ``ADT^A01`` (PID) and ``ORU^R01`` (OBR/OBX).

Deliberately small and strict: it parses delimiters from MSH, un-escapes text, supports
repetitions (``~``) and components (``^``), and reports unmappable content instead of
guessing. Observation codes in coding system ``LN`` (LOINC) or ``L`` (local, via ``ConceptMap``)
are supported; numeric results (``NM``) become ``valueQuantity``, text (``ST/TX``) ``valueString``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from fhir_ehr.mapping.concept_map import DEFAULT_LAB_MAP, ConceptMap

_GENDER = {"M": "male", "F": "female", "O": "other", "U": "unknown", "A": "other", "N": "unknown"}
_STATUS = {
    "F": "final",
    "P": "preliminary",
    "C": "corrected",
    "X": "cancelled",
    "R": "registered",
    "I": "registered",
    "S": "preliminary",
    "D": "entered-in-error",
}


class Hl7Error(ValueError):
    pass


@dataclass
class Segment:
    name: str
    fields: list[str]
    enc: str = "^~\\&"

    def get(self, i: int, default: str = "") -> str:
        """1-based field access (MSH-1 is the field separator, as in the standard)."""
        return self.fields[i - 1] if 0 < i <= len(self.fields) and self.fields[i - 1] else default

    def comp(self, i: int, c: int, default: str = "") -> str:
        parts = self.get(i).split("~")[0].split(self.enc[0])
        return unescape(parts[c - 1], self.enc) if 0 < c <= len(parts) and parts[c - 1] else default

    def reps(self, i: int) -> list[str]:
        return [r for r in self.get(i).split(self.enc[1]) if r]


def unescape(text: str, enc: str = "^~\\&") -> str:
    esc = enc[2]
    table = {"F": "|", "S": enc[0], "T": enc[3], "R": enc[1], "E": esc, "X0A": "\n", "X0D": "\n"}
    return re.sub(
        re.escape(esc) + r"([A-Za-z0-9]+)" + re.escape(esc),
        lambda m: table.get(m.group(1), m.group(0)),
        text,
    )


def parse(message: str) -> list[Segment]:
    lines = [ln for ln in re.split(r"\r\n|\r|\n", message.strip()) if ln.strip()]
    if not lines or not lines[0].startswith("MSH") or len(lines[0]) < 8:
        raise Hl7Error("Message must start with an MSH segment")
    sep = lines[0][3]
    enc = lines[0][4:8]
    segs: list[Segment] = []
    for ln in lines:
        name = ln[:3]
        parts = ln.split(sep)
        # for MSH, field 1 is the separator itself
        parts = ["MSH", sep, *parts[1:]][1:] if name == "MSH" else parts[1:]
        segs.append(Segment(name, parts, enc))
    return segs


def _hl7_dt(v: str) -> str | None:
    d = re.match(r"^(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?", v)
    if not d or not d.group(1):
        return None
    y, mo, da, h, mi, s = d.groups()
    if not mo:
        return y
    if not da:
        return f"{y}-{mo}"
    if not h:
        return f"{y}-{mo}-{da}"
    return f"{y}-{mo}-{da}T{h}:{mi or '00'}:{s or '00'}+00:00"


@dataclass
class Conversion:
    bundle: dict[str, Any]
    warnings: list[str] = field(default_factory=list)


def _patient(pid: Segment, warnings: list[str]) -> dict[str, Any]:
    patient: dict[str, Any] = {"resourceType": "Patient"}
    idents = []
    for rep in pid.reps(3):
        comps = rep.split(pid.enc[0])
        if comps[0]:
            ident: dict[str, Any] = {"value": unescape(comps[0], pid.enc)}
            if len(comps) > 3 and comps[3]:
                ident["system"] = f"urn:hl7v2:authority:{comps[3]}"
            idents.append(ident)
    if idents:
        patient["identifier"] = idents
    names = []
    for rep in pid.reps(5):
        c = [unescape(x, pid.enc) for x in rep.split(pid.enc[0])]
        name: dict[str, Any] = {}
        if c and c[0]:
            name["family"] = c[0]
        if len(c) > 1 and c[1]:
            name["given"] = [c[1], *([c[2]] if len(c) > 2 and c[2] else [])]
        if name:
            names.append(name)
    if names:
        patient["name"] = names
    dob = _hl7_dt(pid.get(7))
    if dob:
        patient["birthDate"] = dob[:10]
    g = pid.get(8)
    if g:
        if g in _GENDER:
            patient["gender"] = _GENDER[g]
        else:
            warnings.append(f"PID-8: unknown administrative sex '{g}'")
    addrs = []
    for rep in pid.reps(11):
        c = [unescape(x, pid.enc) for x in rep.split(pid.enc[0])]
        a: dict[str, Any] = {}
        if c and c[0]:
            a["line"] = [c[0]]
        for idx, key in ((2, "city"), (3, "state"), (4, "postalCode"), (5, "country")):
            if len(c) > idx and c[idx]:
                a[key] = c[idx]
        if a:
            addrs.append(a)
    if addrs:
        patient["address"] = addrs
    return patient


def _observation(
    obx: Segment, subject: str, lab_map: ConceptMap, warnings: list[str], when: str | None
) -> dict[str, Any] | None:
    ident = obx.get(3)
    c = [unescape(x, obx.enc) for x in ident.split(obx.enc[0])]
    code, text, system = ([*c, "", "", ""])[:3]
    coding: dict[str, str] | None = None
    unit = obx.comp(6, 1) or None
    if system == "LN" and code:
        coding = {"system": "http://loinc.org", "code": code}
        if text:
            coding["display"] = text
    elif code:
        target = lab_map.translate("urn:example:legacy-lab", code)
        if target:
            coding = {"system": target.system, "code": target.code, "display": target.display}
            unit = unit or target.unit
        else:
            warnings.append(f"OBX-3: local code '{code}' has no mapping; kept as text only")
    obs: dict[str, Any] = {
        "resourceType": "Observation",
        "status": _STATUS.get(obx.get(11), "final"),
        "code": ({"coding": [coding], "text": text or code} if coding else {"text": text or code}),
        "subject": {"reference": subject},
    }
    if when:
        obs["effectiveDateTime"] = _hl7_dt(obx.get(14)) or when
    vtype, raw = obx.get(2), obx.get(5)
    if vtype == "NM":
        try:
            qty: dict[str, Any] = {"value": float(raw)}
        except ValueError:
            warnings.append(f"OBX-5: '{raw}' is not numeric")
            return None
        if unit:
            qty["unit"] = unit
            qty["system"] = "http://unitsofmeasure.org"
            qty["code"] = unit
        obs["valueQuantity"] = qty
    elif vtype in ("ST", "TX", "FT"):
        obs["valueString"] = unescape(raw, obx.enc)
    else:
        warnings.append(f"OBX-2: value type '{vtype}' is not supported; observation skipped")
        return None
    return obs


def convert(message: str, lab_map: ConceptMap = DEFAULT_LAB_MAP) -> Conversion:
    segs = parse(message)
    msh = segs[0]
    mtype = msh.get(9)
    if not (mtype.startswith("ADT^A01") or mtype.startswith("ORU^R01")):
        raise Hl7Error(f"Unsupported message type '{mtype}' (supported: ADT^A01, ORU^R01)")
    pid = next((s for s in segs if s.name == "PID"), None)
    if pid is None:
        raise Hl7Error("PID segment is required")
    warnings: list[str] = []
    patient = _patient(pid, warnings)
    pfull = "urn:uuid:00000000-0000-4000-8000-000000000001"
    entries: list[dict[str, Any]] = [
        {
            "fullUrl": pfull,
            "resource": patient,
            "request": {
                "method": "POST",
                "url": "Patient",
                **(
                    {"ifNoneExist": "identifier=" + patient["identifier"][0]["value"]}
                    if patient.get("identifier") and "system" not in patient["identifier"][0]
                    else (
                        {
                            "ifNoneExist": "identifier="
                            + patient["identifier"][0]["system"]
                            + "|"
                            + patient["identifier"][0]["value"]
                        }
                        if patient.get("identifier")
                        else {}
                    )
                ),
            },
        }
    ]
    when = _hl7_dt(msh.get(7))
    obr_when = None
    for seg in segs:
        if seg.name == "OBR":
            obr_when = _hl7_dt(seg.get(7))
        elif seg.name == "OBX":
            obs = _observation(seg, pfull, lab_map, warnings, obr_when or when)
            if obs:
                entries.append(
                    {"resource": obs, "request": {"method": "POST", "url": "Observation"}}
                )
    return Conversion({"resourceType": "Bundle", "type": "transaction", "entry": entries}, warnings)
