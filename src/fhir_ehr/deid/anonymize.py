"""De-identification of FHIR resources.

Two modes
---------
``pseudonymize``  keyed (HMAC-SHA256) pseudonyms for ids/identifiers, per-patient *date shifting*
                  (intervals preserved). Re-linkable only by whoever holds the key.
``anonymize``     no identifiers kept, dates generalised to the year, references to
                  non-clinical actors dropped. Not re-linkable.

The rules follow the spirit of the HIPAA Safe Harbor method (names, contacts, detailed
geography, dates, identifiers, free text, attachments). **This is not a certified
de-identification and gives no legal guarantee**; see the README ("Limits").
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import re
from datetime import datetime, timedelta
from typing import Any, Literal

from fhir_ehr.fhir.util import parse_instant, split_reference, utcnow

Mode = Literal["pseudonymize", "anonymize"]

_DATE_RE = re.compile(r"^\d{4}(-\d{2}(-\d{2}(T[\d:.]+(Z|[+-]\d{2}:\d{2})?)?)?)?$")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_URL = re.compile(r"https?://\S+")
_CPF = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
_PHONE = re.compile(r"(?<!\w)\+?\d[\d\s().-]{7,}\d")
_LONG_NUM = re.compile(r"\b\d{6,}\b")
_ISO_IN_TEXT = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b")

#: string leaves under these keys are structural/coded and must stay intact
_STRUCTURAL = frozenset(
    {
        "resourceType",
        "id",
        "system",
        "code",
        "display",
        "status",
        "url",
        "versionId",
        "profile",
        "use",
        "gender",
        "intent",
        "unit",
        "language",
        "mode",
        "contentType",
        "version",
        "action",
        "outcome",
        "relationship",
        "type",
        "reference",
        "class",
        "priority",
        "criticality",
        "clinicalStatus",
        "verificationStatus",
        "category",
        "scope",
        "lastUpdated",
        "tag",
        "security",
    }
)
_DROP_KEYS = frozenset(
    {"photo", "contact", "extension", "modifierExtension", "signature", "contained", "telecom"}
)


class Deidentifier:
    def __init__(
        self, key: bytes, mode: Mode = "pseudonymize", now: datetime | None = None
    ) -> None:
        self.key = key
        self.mode: Mode = mode
        self.now = now or utcnow()
        self._shift_cache: dict[str, int] = {}
        self._patient_id: str | None = None
        self._secrets: set[str] = set()

    # ------------------------------------------------------------- primitives
    def _h(self, value: str) -> str:
        return hmac.new(self.key, value.encode(), hashlib.sha256).hexdigest()

    def pseudo_id(self, rtype: str, rid: str) -> str:
        return self._h(f"{rtype}/{rid}")[:32]

    def _shift_days(self) -> int:
        pid = self._patient_id or ""
        if pid not in self._shift_cache:
            n = int(self._h(f"shift:{pid}")[:8], 16)
            self._shift_cache[pid] = (n % 731) - 365 or 1
        return self._shift_cache[pid]

    def _date(self, value: str) -> str:
        if self.mode == "anonymize":
            return value[:4]
        if len(value) <= 7:  # year / year-month: shifting would misrepresent precision
            return value[:4]
        dt = parse_instant(value) + timedelta(days=self._shift_days())
        return (
            dt.strftime("%Y-%m-%d") if len(value) == 10 else dt.strftime("%Y-%m-%dT%H:%M:%S+00:00")
        )

    # ------------------------------------------------------------------ text
    def scrub_text(self, text: str) -> str:
        out = text
        for secret in sorted(self._secrets, key=len, reverse=True):
            out = re.sub(re.escape(secret), "[REDACTED]", out, flags=re.IGNORECASE)
        for rx, tag in (
            (_EMAIL, "[EMAIL]"),
            (_URL, "[URL]"),
            (_CPF, "[ID]"),
            (_PHONE, "[PHONE]"),
            (_LONG_NUM, "[NUMBER]"),
            (_ISO_IN_TEXT, "[DATE]"),
        ):
            out = rx.sub(tag, out)
        return out

    def _collect_secrets(self, patient: dict[str, Any]) -> None:
        secrets: set[str] = set()
        for n in patient.get("name", []):
            secrets |= {s for s in [n.get("family"), *n.get("given", []), n.get("text")] if s}
        for ident in patient.get("identifier", []):
            if ident.get("value"):
                secrets.add(str(ident["value"]))
        for t in patient.get("telecom", []):
            if t.get("value"):
                secrets.add(t["value"])
        for a in patient.get("address", []):
            secrets |= {s for s in [*a.get("line", []), a.get("city")] if s}
        self._secrets = {s for s in secrets if len(s) >= 3}

    # ----------------------------------------------------------------- walk
    def _ref(self, ref: str) -> str | None:
        sr = split_reference(ref)
        if not sr:
            return None
        if self.mode == "anonymize" and sr[0] in ("Practitioner", "Organization"):
            return None
        return f"{sr[0]}/{self.pseudo_id(*sr)}"

    def _walk(self, node: Any, key: str | None = None) -> Any:
        if isinstance(node, dict):
            out: dict[str, Any] = {}
            for k, v in node.items():
                if k in _DROP_KEYS:
                    continue
                if k == "identifier":
                    if self.mode == "anonymize":
                        continue
                    items = v if isinstance(v, list) else [v]
                    ids = [
                        {
                            "system": "urn:fhir-patient-record:pseudonym",
                            "value": self._h(f"{i.get('system', '')}|{i.get('value', '')}")[:24],
                        }
                        for i in items
                        if isinstance(i, dict) and i.get("value")
                    ]
                    out[k] = ids if isinstance(v, list) else (ids[0] if ids else None)
                    if out[k] in (None, []):
                        del out[k]
                    continue
                if k == "reference" and isinstance(v, str):
                    if v.startswith(("urn:", "#")):
                        continue
                    new = self._ref(v)
                    if new is None:
                        continue
                    out[k] = new
                    continue
                if k == "attachment" and isinstance(v, dict):
                    out[k] = {a: b for a, b in v.items() if a in ("contentType", "language")}
                    continue
                res = self._walk(v, k)
                if res is None or (isinstance(res, dict | list) and not res):
                    continue
                out[k] = res
            # a Reference whose "reference" was dropped keeps nothing identifying
            if set(out) <= {"display"} and "display" in out and key not in (None, "coding"):
                return None
            return out
        if isinstance(node, list):
            items = [self._walk(i, key) for i in node]
            return [i for i in items if i not in (None, {}, [])]
        if isinstance(node, str):
            if key in _STRUCTURAL:
                return node
            if _DATE_RE.match(node) and key not in (
                "valueString",
                "text",
                "description",
                "comment",
            ):
                return self._date(node)
            return self.scrub_text(node)
        return node

    # ------------------------------------------------------------- resources
    def _patient(self, p: dict[str, Any]) -> dict[str, Any]:
        out = {
            k: v
            for k, v in p.items()
            if k
            in (
                "resourceType",
                "id",
                "gender",
                "birthDate",
                "deceasedBoolean",
                "deceasedDateTime",
                "maritalStatus",
                "communication",
                "active",
                "multipleBirthBoolean",
                "meta",
                "identifier",
                "managingOrganization",
                "generalPractitioner",
                "address",
            )
        }
        if "birthDate" in out:
            year = int(out["birthDate"][:4])
            out["birthDate"] = (
                str(max(year, self.now.year - 90)) if year <= self.now.year - 90 else str(year)
            )
        if "deceasedDateTime" in out:
            out["deceasedDateTime"] = out["deceasedDateTime"][:4]
        addrs = []
        for a in out.get("address", []):
            addr: dict[str, Any] = {k: a[k] for k in ("state", "country") if a.get(k)}
            if a.get("postalCode"):
                addr["postalCode"] = re.sub(r"\D", "", a["postalCode"])[:3]  # coarse area only
            if addr:
                addrs.append(addr)
        if addrs:
            out["address"] = addrs
        else:
            out.pop("address", None)
        return out

    def deidentify_resource(self, resource: dict[str, Any]) -> dict[str, Any] | None:
        rtype = resource["resourceType"]
        if rtype in ("AuditEvent", "Provenance", "Consent"):
            return None
        src = copy.deepcopy(resource)
        if rtype == "Patient":
            src = self._patient(src)
        elif rtype == "Practitioner":
            src = {"resourceType": rtype, "id": src["id"], "active": True}
        elif rtype == "Organization":
            src = {
                "resourceType": rtype,
                "id": src["id"],
                "name": f"Organization {self.pseudo_id(rtype, src['id'])[:6]}",
            }
        src.pop("text", None)
        if self.mode == "anonymize":
            src.pop("meta", None)
        if "meta" in src:
            src["meta"] = {
                k: v for k, v in src["meta"].items() if k in ("versionId", "lastUpdated")
            }
        original_id = src["id"]
        out = self._walk(src)
        out["id"] = self.pseudo_id(rtype, original_id)
        out["resourceType"] = rtype
        out.setdefault("meta", {}).setdefault("security", []).append(
            {
                "system": "http://terminology.hl7.org/CodeSystem/v3-ObservationValue",
                "code": "ANONYED" if self.mode == "anonymize" else "PSEUDED",
                "display": "anonymized" if self.mode == "anonymize" else "pseudonymized",
            }
        )
        return out  # type: ignore[no-any-return]

    def deidentify_documents(
        self, docs: list[dict[str, Any]], patient_id: str
    ) -> list[dict[str, Any]]:
        self._patient_id = patient_id
        patient = next(
            (d for d in docs if d["resourceType"] == "Patient" and d["id"] == patient_id), None
        )
        if patient is not None:
            self._collect_secrets(patient)
        out = []
        for d in docs:
            r = self.deidentify_resource(d)
            if r is not None:
                out.append(r)
        return out


def residual_identifiers(text: str, source_patient: dict[str, Any]) -> list[str]:
    """Return direct identifiers of ``source_patient`` that still appear in ``text``."""
    lowered = text.lower()
    values: set[str] = set()
    for n in source_patient.get("name", []):
        values |= {s for s in [n.get("family"), *n.get("given", [])] if s}
    for i in source_patient.get("identifier", []):
        if i.get("value"):
            values.add(str(i["value"]))
    for t in source_patient.get("telecom", []):
        if t.get("value"):
            values.add(t["value"])
    for a in source_patient.get("address", []):
        values |= {s for s in [*a.get("line", [])] if s}
    if source_patient.get("birthDate"):
        values.add(source_patient["birthDate"])
    values.add(source_patient["id"])
    return sorted(v for v in values if len(v) >= 3 and v.lower() in lowered)
