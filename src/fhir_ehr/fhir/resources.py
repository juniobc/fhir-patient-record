"""Supported resource types and compartment definitions."""

from __future__ import annotations

#: Types clients may create/update/delete.
WRITABLE_TYPES: tuple[str, ...] = (
    "Patient",
    "Encounter",
    "Condition",
    "Observation",
    "AllergyIntolerance",
    "MedicationRequest",
    "MedicationStatement",
    "Immunization",
    "Procedure",
    "DiagnosticReport",
    "DocumentReference",
    "Practitioner",
    "Organization",
    "Consent",
    "Provenance",
)
#: Server-generated, read-only through the API.
SYSTEM_TYPES: tuple[str, ...] = ("AuditEvent",)
SUPPORTED_TYPES: tuple[str, ...] = (*WRITABLE_TYPES, *SYSTEM_TYPES)

#: Paths (per type) holding the reference to the owning Patient (Patient compartment).
PATIENT_PATHS: dict[str, tuple[str, ...]] = {
    "Encounter": ("subject",),
    "Condition": ("subject",),
    "Observation": ("subject",),
    "AllergyIntolerance": ("patient",),
    "MedicationRequest": ("subject",),
    "MedicationStatement": ("subject",),
    "Immunization": ("patient",),
    "Procedure": ("subject",),
    "DiagnosticReport": ("subject",),
    "DocumentReference": ("subject",),
    "Consent": ("patient",),
}

#: Types without a patient (reference data).
NON_PATIENT_TYPES = frozenset({"Practitioner", "Organization"})

#: Elements that must point at a Patient (type-safety on references).
PATIENT_REF_TYPES: dict[str, tuple[str, ...]] = PATIENT_PATHS
