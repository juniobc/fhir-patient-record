"""Resource validation.

Three layers, in order:

1. **Structure & datatypes** - ``fhir.resources`` (R4B models, pydantic v2).
2. **Bindings** - *required* bindings checked against the code lists defined by the
   FHIR specification (``fhir.resources`` does not check them); preferred/extensible
   bindings produce warnings when the code is unknown in our curated subset.
3. **Invariants** - a curated set of rules (FHIRPath invariants that matter clinically,
   period ordering, patient-reference typing).
"""

from __future__ import annotations

from typing import Any

from fhir.resources.R4B import get_fhir_model_class
from pydantic import ValidationError

from fhir_ehr.fhir import resources as R
from fhir_ehr.fhir.errors import FhirError
from fhir_ehr.terminology import data as T
from fhir_ehr.terminology import service as terminology

Issue = dict[str, Any]

# required bindings: (type, dotted path) -> allowed codes
_REQUIRED: dict[tuple[str, str], frozenset[str]] = {
    ("Patient", "gender"): frozenset({"male", "female", "other", "unknown"}),
    ("Practitioner", "gender"): frozenset({"male", "female", "other", "unknown"}),
    ("Encounter", "status"): frozenset(
        {
            "planned",
            "arrived",
            "triaged",
            "in-progress",
            "onleave",
            "finished",
            "cancelled",
            "entered-in-error",
            "unknown",
        }
    ),
    ("Observation", "status"): frozenset(
        {
            "registered",
            "preliminary",
            "final",
            "amended",
            "corrected",
            "cancelled",
            "entered-in-error",
            "unknown",
        }
    ),
    ("DiagnosticReport", "status"): frozenset(
        {
            "registered",
            "partial",
            "preliminary",
            "final",
            "amended",
            "corrected",
            "appended",
            "cancelled",
            "entered-in-error",
            "unknown",
        }
    ),
    ("MedicationRequest", "status"): frozenset(
        {
            "active",
            "on-hold",
            "cancelled",
            "completed",
            "entered-in-error",
            "stopped",
            "draft",
            "unknown",
        }
    ),
    ("MedicationRequest", "intent"): frozenset(
        {
            "proposal",
            "plan",
            "order",
            "original-order",
            "reflex-order",
            "filler-order",
            "instance-order",
            "option",
        }
    ),
    ("MedicationStatement", "status"): frozenset(
        {
            "active",
            "completed",
            "entered-in-error",
            "intended",
            "stopped",
            "on-hold",
            "unknown",
            "not-taken",
        }
    ),
    ("Immunization", "status"): frozenset({"completed", "entered-in-error", "not-done"}),
    ("Procedure", "status"): frozenset(
        {
            "preparation",
            "in-progress",
            "not-done",
            "on-hold",
            "stopped",
            "completed",
            "entered-in-error",
            "unknown",
        }
    ),
    ("DocumentReference", "status"): frozenset({"current", "superseded", "entered-in-error"}),
    ("Consent", "status"): frozenset(
        {"draft", "proposed", "active", "rejected", "inactive", "entered-in-error"}
    ),
    ("AllergyIntolerance", "type"): frozenset({"allergy", "intolerance"}),
    ("Consent", "provision.type"): frozenset({"deny", "permit"}),
}

# required bindings on CodeableConcept -> (type, path) -> (system, codes)
_REQUIRED_CC: dict[tuple[str, str], tuple[str, frozenset[str]]] = {
    ("Condition", "clinicalStatus"): (T.COND_CLIN, frozenset(T.CODE_SYSTEMS[T.COND_CLIN])),
    ("Condition", "verificationStatus"): (T.COND_VER, frozenset(T.CODE_SYSTEMS[T.COND_VER])),
    ("AllergyIntolerance", "clinicalStatus"): (
        T.ALLERGY_CLIN,
        frozenset(T.CODE_SYSTEMS[T.ALLERGY_CLIN]),
    ),
    ("AllergyIntolerance", "verificationStatus"): (
        T.ALLERGY_VER,
        frozenset(T.CODE_SYSTEMS[T.ALLERGY_VER]),
    ),
}

# example/preferred bindings we check softly: (type, path) -> value-set id
_SOFT: dict[tuple[str, str], str] = {
    ("Condition", "code"): "condition-code",
    ("Observation", "code"): "observation-code",
    ("AllergyIntolerance", "code"): "allergy-substance",
    ("Procedure", "code"): "procedure-code",
    ("Immunization", "vaccineCode"): "vaccine-code",
}


def _get(node: Any, path: str) -> list[Any]:
    cur = [node]
    for part in path.split("."):
        nxt: list[Any] = []
        for n in cur:
            if isinstance(n, dict) and part in n:
                v = n[part]
                nxt.extend(v if isinstance(v, list) else [v])
        cur = nxt
    return cur


def _issue(severity: str, code: str, diag: str, expr: str | None = None) -> Issue:
    issue: Issue = {"severity": severity, "code": code, "diagnostics": diag}
    if expr:
        issue["expression"] = [expr]
    return issue


def _walk_periods(node: Any, path: str, out: list[Issue]) -> None:
    if isinstance(node, dict):
        start, end = node.get("start"), node.get("end")
        if (
            isinstance(start, str)
            and isinstance(end, str)
            and set(node) <= {"start", "end", "id", "extension"}
        ):
            try:
                from fhir_ehr.fhir.util import parse_instant

                if parse_instant(end) < parse_instant(start):
                    out.append(
                        _issue(
                            "error",
                            "invariant",
                            "per-1: Period.start must not be after Period.end",
                            path,
                        )
                    )
            except ValueError:
                pass
        for k, v in node.items():
            _walk_periods(v, f"{path}.{k}", out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _walk_periods(v, f"{path}[{i}]", out)


def _structure(resource: dict[str, Any]) -> list[Issue]:
    rtype = resource.get("resourceType")
    if not isinstance(rtype, str):
        return [_issue("error", "required", "resourceType is required", "resourceType")]
    try:
        model = get_fhir_model_class(rtype)
    except KeyError:
        return [_issue("error", "not-supported", f"Unknown resource type {rtype}", "resourceType")]
    try:
        model.model_validate(resource)
    except ValidationError as exc:
        issues = []
        for err in exc.errors():
            loc = ".".join(str(p) for p in err["loc"] if p not in ("__root__",))
            issues.append(
                _issue("error", "structure", f"{err['msg']}", f"{rtype}.{loc}" if loc else rtype)
            )
        return issues
    return []


def _bindings(rtype: str, resource: dict[str, Any]) -> list[Issue]:
    issues: list[Issue] = []
    for (t, path), allowed in _REQUIRED.items():
        if t != rtype:
            continue
        for v in _get(resource, path):
            if isinstance(v, str) and v not in allowed:
                issues.append(
                    _issue(
                        "error",
                        "code-invalid",
                        f"'{v}' is not an allowed code (required binding)",
                        f"{rtype}.{path}",
                    )
                )
    for (t, path), (system, allowed) in _REQUIRED_CC.items():
        if t != rtype:
            continue
        for cc in _get(resource, path):
            for coding in cc.get("coding", []) if isinstance(cc, dict) else []:
                if coding.get("system") != system or coding.get("code") not in allowed:
                    issues.append(
                        _issue(
                            "error",
                            "code-invalid",
                            f"Coding {coding.get('system')}|{coding.get('code')} violates the "
                            "required "
                            f"binding ({system})",
                            f"{rtype}.{path}",
                        )
                    )
    for (t, path), vs in _SOFT.items():
        if t != rtype:
            continue
        for cc in _get(resource, path):
            for coding in cc.get("coding", []) if isinstance(cc, dict) else []:
                system, code = coding.get("system"), coding.get("code")
                if not system or not code:
                    continue
                if terminology.known_system(system):
                    display = terminology.lookup(system, code)
                    if display is None:
                        issues.append(
                            _issue(
                                "warning",
                                "code-invalid",
                                f"{system}|{code} is not in the curated subset of '{vs}' "
                                "(example/preferred binding: accepted)",
                                f"{rtype}.{path}",
                            )
                        )
    return issues


def _invariants(rtype: str, resource: dict[str, Any]) -> list[Issue]:
    issues: list[Issue] = []
    _walk_periods(resource, rtype, issues)
    if rtype == "Observation":
        has_value = any(k.startswith("value") for k in resource)
        if not (
            has_value
            or resource.get("dataAbsentReason")
            or resource.get("component")
            or resource.get("hasMember")
        ):
            issues.append(
                _issue(
                    "error",
                    "invariant",
                    "obs-6: dataAbsentReason SHALL only be present if value[x] is not present "
                    "(and a result needs value, component, hasMember or dataAbsentReason)",
                    "Observation",
                )
            )
        if has_value and resource.get("dataAbsentReason"):
            issues.append(
                _issue(
                    "error",
                    "invariant",
                    "obs-6: dataAbsentReason and value[x] are mutually exclusive",
                    "Observation.dataAbsentReason",
                )
            )
    if rtype == "AllergyIntolerance":
        ver = [
            c.get("code")
            for cc in _get(resource, "verificationStatus")
            for c in cc.get("coding", [])
        ]
        if "entered-in-error" not in ver and not resource.get("clinicalStatus"):
            issues.append(
                _issue(
                    "error",
                    "invariant",
                    "ait-1: clinicalStatus SHALL be present unless verificationStatus "
                    "is entered-in-error",
                    "AllergyIntolerance.clinicalStatus",
                )
            )
    if rtype == "Condition":
        ver = [
            c.get("code")
            for cc in _get(resource, "verificationStatus")
            for c in cc.get("coding", [])
        ]
        if "entered-in-error" not in ver and not resource.get("clinicalStatus"):
            issues.append(
                _issue(
                    "error",
                    "invariant",
                    "con-3: clinicalStatus SHALL be present unless verificationStatus "
                    "is entered-in-error",
                    "Condition.clinicalStatus",
                )
            )
    for path in R.PATIENT_PATHS.get(rtype, ()):
        for ref in _get(resource, f"{path}.reference"):
            if (
                isinstance(ref, str)
                and not ref.startswith(("urn:uuid:", "urn:oid:"))
                and "?" not in ref
                and "Patient/" not in ref
            ):
                issues.append(
                    _issue(
                        "error",
                        "invariant",
                        f"{rtype}.{path} must reference a Patient",
                        f"{rtype}.{path}",
                    )
                )
        if not _get(resource, path):
            issues.append(
                _issue(
                    "error",
                    "required",
                    f"{rtype}.{path} (the patient) is required by this server",
                    f"{rtype}.{path}",
                )
            )
    if rtype == "Patient":
        for d in _get(resource, "deceasedBoolean"):
            if d is True and "deceasedDateTime" in resource:
                issues.append(_issue("error", "invariant", "deceased[x] has one value", "Patient"))
    return issues


def validate(resource: dict[str, Any]) -> list[Issue]:
    """Return all issues (errors and warnings) for a resource."""
    issues = _structure(resource)
    if any(i["severity"] == "error" for i in issues):
        return issues
    rtype = resource["resourceType"]
    return [*issues, *_bindings(rtype, resource), *_invariants(rtype, resource)]


def ensure_valid(resource: dict[str, Any]) -> list[Issue]:
    """Raise ``FhirError(422)`` on any error; return the warnings."""
    issues = validate(resource)
    errors = [i for i in issues if i["severity"] == "error"]
    if errors:
        first, *rest = errors
        raise FhirError(
            422,
            first["code"],
            first["diagnostics"],
            expression=first.get("expression"),
            issues=[*rest, *[i for i in issues if i["severity"] != "error"]],
        )
    return issues
