"""Authenticated caller."""

from __future__ import annotations

from dataclasses import dataclass, field

from fhir_ehr.security.scopes import Scope


@dataclass
class Principal:
    subject: str
    roles: frozenset[str]
    scopes: list[Scope]
    patient_id: str | None = None
    practitioner_id: str | None = None
    organization_id: str | None = None
    break_glass_reason: str | None = None
    client_ip: str | None = None
    claims: dict[str, object] = field(default_factory=dict)

    def has_role(self, *roles: str) -> bool:
        return bool(self.roles & set(roles))

    @property
    def actor_refs(self) -> set[str]:
        refs = set()
        if self.practitioner_id:
            refs.add(f"Practitioner/{self.practitioner_id}")
        if self.organization_id:
            refs.add(f"Organization/{self.organization_id}")
        if self.patient_id:
            refs.add(f"Patient/{self.patient_id}")
        return refs
