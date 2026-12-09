"""Demo identities for the built-in authorisation server (synthetic, development only)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DemoUser:
    username: str
    roles: tuple[str, ...]
    context: str  # scope context granted: patient | user | system
    practitioner: str | None = None
    organization: str | None = None


DEMO_USERS: dict[str, DemoUser] = {
    "dr.alves": DemoUser("dr.alves", ("clinician",), "user", "demo-practitioner-1", "demo-org-1"),
    "dr.costa": DemoUser("dr.costa", ("clinician",), "user", "demo-practitioner-2", "demo-org-2"),
    "admin": DemoUser("admin", ("admin",), "user"),
    "auditor": DemoUser("auditor", ("auditor",), "user"),
    "researcher": DemoUser("researcher", ("researcher",), "user"),
    "patient": DemoUser("patient", ("patient",), "patient"),
    "importer": DemoUser("importer", ("system",), "system"),
}

DEFAULT_SCOPE = {
    "user": "openid fhirUser user/*.cruds",
    "patient": "openid fhirUser patient/*.rs launch/patient",
    "system": "system/*.cruds",
}
