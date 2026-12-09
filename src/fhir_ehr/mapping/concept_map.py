"""Declarative local-code -> standard-code mapping (a tiny FHIR ConceptMap)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Target:
    system: str
    code: str
    display: str
    unit: str | None = None  # UCUM


class ConceptMap:
    def __init__(self, entries: dict[tuple[str, str], Target]) -> None:
        self._entries = entries

    def translate(self, local_system: str, local_code: str) -> Target | None:
        return self._entries.get((local_system, local_code.strip().upper()))

    @classmethod
    def from_rows(cls, local_system: str, rows: dict[str, Target]) -> ConceptMap:
        return cls({(local_system, k.upper()): v for k, v in rows.items()})


LOINC = "http://loinc.org"
#: Example local lab codes of a fictional legacy system.
DEFAULT_LAB_MAP = ConceptMap.from_rows(
    "urn:example:legacy-lab",
    {
        "GLI": Target(LOINC, "2339-0", "Glucose [Mass/volume] in Blood", "mg/dL"),
        "HB": Target(LOINC, "718-7", "Hemoglobin [Mass/volume] in Blood", "g/dL"),
        "FC": Target(LOINC, "8867-4", "Heart rate", "/min"),
        "PESO": Target(LOINC, "29463-7", "Body weight", "kg"),
        "TEMP": Target(LOINC, "8310-5", "Body temperature", "Cel"),
        "COLT": Target(LOINC, "2093-3", "Cholesterol [Mass/volume] in Serum or Plasma", "mg/dL"),
    },
)
