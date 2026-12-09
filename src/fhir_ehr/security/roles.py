"""Role -> permission matrix (coarse RBAC; scopes and consent narrow it further)."""

from __future__ import annotations

from fhir_ehr.fhir.resources import NON_PATIENT_TYPES, PATIENT_PATHS, WRITABLE_TYPES

CLINICAL = frozenset(PATIENT_PATHS) | {"Patient", "Provenance"}
REFERENCE_DATA = frozenset(NON_PATIENT_TYPES)
ALL = frozenset(WRITABLE_TYPES)

READ_ACTIONS = ("read", "vread", "history", "search")
WRITE_ACTIONS = ("create", "update", "delete")

#: role -> action -> allowed types
ROLE_MATRIX: dict[str, dict[str, frozenset[str]]] = {
    "clinician": {
        **dict.fromkeys(READ_ACTIONS, CLINICAL | REFERENCE_DATA),
        **{a: (CLINICAL | {"Consent"}) - {"Provenance"} for a in WRITE_ACTIONS},
    },
    "patient": {
        **{a: (CLINICAL | REFERENCE_DATA | {"AuditEvent"}) for a in READ_ACTIONS},
        "create": frozenset({"Consent"}),
        "update": frozenset({"Consent"}),
        "delete": frozenset(),
    },
    "admin": {  # administrates reference data and reads the audit trail; no clinical data
        **{a: REFERENCE_DATA | {"AuditEvent"} for a in READ_ACTIONS},
        **dict.fromkeys(WRITE_ACTIONS, REFERENCE_DATA),
    },
    "auditor": {
        **{a: frozenset({"AuditEvent", "Provenance"}) for a in READ_ACTIONS},
        **{a: frozenset() for a in WRITE_ACTIONS},
    },
    "researcher": {  # only de-identified output via $deidentify; no direct reads
        **{a: frozenset() for a in (*READ_ACTIONS, *WRITE_ACTIONS)},
    },
    "system": {  # integrations / importers
        **{a: ALL | {"AuditEvent"} for a in READ_ACTIONS},
        **dict.fromkeys(WRITE_ACTIONS, ALL),
    },
}

#: operation -> roles that may invoke it
OPERATION_ROLES: dict[str, frozenset[str]] = {
    "everything": frozenset({"clinician", "patient", "system"}),
    "summary": frozenset({"clinician", "patient", "system"}),
    "deidentify": frozenset({"researcher", "system"}),
}


def role_allows(roles: frozenset[str], action: str, rtype: str) -> bool:
    return any(rtype in ROLE_MATRIX.get(r, {}).get(action, frozenset()) for r in roles)
