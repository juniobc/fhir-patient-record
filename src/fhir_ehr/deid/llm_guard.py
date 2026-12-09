"""The only supported path from patient data to a language model.

``LLMGateway.ask`` de-identifies the record, renders compact clinical text, runs a residual
identifier check against the *source* patient and refuses to call the model if anything leaks.
No model provider is bundled: pass any ``complete(prompt) -> str`` callable.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fhir_ehr.deid.anonymize import Deidentifier, residual_identifiers
from fhir_ehr.ips import label


class PrivacyViolation(RuntimeError):
    """Raised instead of sending text that still contains direct identifiers."""


def render_clinical_text(docs: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    patient = next((d for d in docs if d["resourceType"] == "Patient"), None)
    if patient:
        lines.append(
            f"Patient: gender={patient.get('gender', 'unknown')}, "
            f"birth year={patient.get('birthDate', 'unknown')}"
        )
    sections = [
        ("Conditions", "Condition"),
        ("Allergies", "AllergyIntolerance"),
        ("Medications", "MedicationRequest"),
        ("Medication statements", "MedicationStatement"),
        ("Immunizations", "Immunization"),
        ("Procedures", "Procedure"),
        ("Observations", "Observation"),
    ]
    for title, rtype in sections:
        items = [d for d in docs if d["resourceType"] == rtype]
        if items:
            lines.append(f"{title}:")
            lines += [f"- {label(d)}" for d in items]
    return "\n".join(lines)


class LLMGateway:
    def __init__(self, complete: Callable[[str], str], key: bytes) -> None:
        self._complete = complete
        self._key = key

    def build_prompt(self, question: str, docs: list[dict[str, Any]], patient_id: str) -> str:
        source = next(d for d in docs if d["resourceType"] == "Patient" and d["id"] == patient_id)
        deid = Deidentifier(self._key, "anonymize").deidentify_documents(docs, patient_id)
        context = render_clinical_text(deid)
        leaks = residual_identifiers(context + "\n" + question, source)
        if leaks:
            raise PrivacyViolation(f"{len(leaks)} direct identifier(s) would reach the model")
        return f"{question}\n\n--- de-identified record ---\n{context}"

    def ask(self, question: str, docs: list[dict[str, Any]], patient_id: str) -> str:
        return self._complete(self.build_prompt(question, docs, patient_id))
