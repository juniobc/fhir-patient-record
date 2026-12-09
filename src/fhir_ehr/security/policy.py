"""Access decisions: role matrix + SMART scopes + patient compartment + Consent.

Consent model (deliberately simple and documented):

* Only ``Consent`` resources with ``status=active`` and (if present) ``provision.period``
  covering *now* are considered; only the top-level ``provision`` is evaluated.
* ``provision.type = deny`` with no ``provision.actor``  -> deny everyone (except the patient,
  and break-glass for clinicians).
* ``provision.type = deny`` with actors -> deny those practitioners/organisations.
* ``consent_policy = opt-out`` (default): access is permitted unless denied.
* ``consent_policy = opt-in``: access needs an active ``permit`` that names the actor or no actor.
* A clinician may "break the glass" with ``X-Break-Glass: <reason>``; this bypasses Consent,
  never the role matrix or scopes, and is always audited with purpose BTG.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.orm import Session

from fhir_ehr.config import Settings
from fhir_ehr.db import ResourceRow
from fhir_ehr.fhir.errors import FhirError, forbidden, unauthorized
from fhir_ehr.fhir.util import parse_instant, split_reference, utcnow
from fhir_ehr.security.principal import Principal
from fhir_ehr.security.roles import OPERATION_ROLES, role_allows

#: exempt from the consent filter: Consent (so it stays manageable) and the audit trail
CONSENT_EXEMPT = frozenset({"Consent", "AuditEvent"})


def _in_period(consent: dict[str, Any], now: datetime) -> bool:
    period = consent.get("provision", {}).get("period")
    if not period:
        return True
    try:
        if period.get("start") and parse_instant(period["start"]) > now:
            return False
        if period.get("end") and parse_instant(period["end"]) < now:
            return False
    except ValueError:
        return False
    return True


def _actor_match(consent: dict[str, Any], principal: Principal) -> bool | None:
    """None = applies to everyone; True/False = names the principal or not."""
    actors = consent.get("provision", {}).get("actor", [])
    refs = {a.get("reference", {}).get("reference") for a in actors}
    refs.discard(None)
    if not refs:
        return None
    return bool(refs & principal.actor_refs)


class AccessPolicy:
    def __init__(self, session: Session, settings: Settings, principal: Principal) -> None:
        self.session = session
        self.settings = settings
        self.principal = principal
        self._consents: list[dict[str, Any]] | None = None
        self.break_glass_used = False

    # ---------------------------------------------------------------- consent
    def _active_consents(self) -> list[tuple[str, dict[str, Any]]]:
        if self._consents is None:
            now = utcnow()
            rows = self.session.scalars(
                select(ResourceRow).where(
                    ResourceRow.resource_type == "Consent",
                    ResourceRow.deleted.is_(False),
                    ResourceRow.patient_id.is_not(None),
                )
            )
            self._consents = [
                {"patient": r.patient_id, "doc": r.data}
                for r in rows
                if r.data and r.data.get("status") == "active" and _in_period(r.data, now)
            ]
        return [(c["patient"], c["doc"]) for c in self._consents]

    def _consent_blocks(self, patient_id: str) -> bool:
        """True if consent forbids the principal from accessing the patient's data."""
        p = self.principal
        if p.patient_id == patient_id:
            return False
        mine = [(pid, c) for pid, c in self._active_consents() if pid == patient_id]
        for _pid, c in mine:
            if c.get("provision", {}).get("type") == "deny" and _actor_match(c, p) is not False:
                return True
        if self.settings.consent_policy == "opt-in":
            return not any(
                c.get("provision", {}).get("type") == "permit" and _actor_match(c, p) is not False
                for _pid, c in mine
            )
        return False

    def _can_break_glass(self) -> bool:
        return bool(self.principal.break_glass_reason) and self.principal.has_role("clinician")

    def _denied_or_allowed_patients(self) -> tuple[set[str], set[str] | None]:
        """(denied ids, allowed ids or None) for SQL restriction in searches."""
        denied: set[str] = set()
        allowed: set[str] = set()
        p = self.principal
        for pid, c in self._active_consents():
            if pid == p.patient_id:
                continue
            match = _actor_match(c, p)
            ptype = c.get("provision", {}).get("type")
            if ptype == "deny" and match is not False:
                denied.add(pid)
            elif ptype == "permit" and match is not False:
                allowed.add(pid)
        if self.settings.consent_policy == "opt-in":
            return denied, allowed - denied
        return denied, None

    # ------------------------------------------------------------ authorisation
    def _scope_ok(self, action: str, rtype: str) -> list[str]:
        return [s.context for s in self.principal.scopes if s.allows(action, rtype)]

    def _compartment_restricted(self, contexts: list[str]) -> bool:
        return self.principal.has_role("patient") or all(c == "patient" for c in contexts)

    def check(
        self,
        action: str,
        rtype: str,
        patient_id: str | None = None,
        *,
        own_patient_resource: bool = False,
    ) -> None:
        """Raise 403 unless ``action`` on ``rtype`` (belonging to ``patient_id``) is allowed."""
        p = self.principal
        if not role_allows(p.roles, action, rtype):
            raise forbidden(f"Role(s) {sorted(p.roles)} may not {action} {rtype}")
        contexts = self._scope_ok(action, rtype)
        if not contexts:
            raise forbidden(f"Token scopes do not allow {action} on {rtype}")
        if self._compartment_restricted(contexts):
            if p.patient_id is None:
                raise forbidden("Patient-context access requires a patient launch context")
            if rtype not in ("Practitioner", "Organization") and patient_id != p.patient_id:
                raise forbidden("Access limited to the authorised patient's own record")
        if patient_id and rtype not in CONSENT_EXEMPT and self._consent_blocks(patient_id):
            if self._can_break_glass():
                self.break_glass_used = True
            else:
                raise forbidden("Access denied by the patient's consent directive")

    def check_operation(self, operation: str, patient_id: str) -> None:
        p = self.principal
        if not p.roles & OPERATION_ROLES[operation]:
            raise forbidden(f"Role(s) {sorted(p.roles)} may not invoke ${operation}")
        if not any(s.rtype in ("*", "Patient") and "r" in s.perms for s in p.scopes):
            raise forbidden("Token scopes do not allow reading Patient")
        if p.has_role("patient") and p.patient_id != patient_id:
            raise forbidden("Access limited to the authorised patient's own record")
        if self._consent_blocks(patient_id):
            if self._can_break_glass():
                self.break_glass_used = True
            else:
                raise forbidden("Access denied by the patient's consent directive")

    def restrict(self, action: str = "search") -> Callable[[str, Any], list[ColumnElement[bool]]]:
        """SQL restrictions for searches (compartment + consent), per resource type."""
        p = self.principal
        denied, allowed = self._denied_or_allowed_patients()
        glass = self._can_break_glass()

        def clauses(rtype: str, R: Any) -> list[ColumnElement[bool]]:
            if not role_allows(p.roles, action, rtype):
                raise forbidden(f"Role(s) {sorted(p.roles)} may not {action} {rtype}")
            contexts = self._scope_ok(action, rtype)
            if not contexts:
                raise forbidden(f"Token scopes do not allow {action} on {rtype}")
            out: list[ColumnElement[bool]] = []
            if self._compartment_restricted(contexts):
                if p.patient_id is None:
                    raise forbidden("Patient-context access requires a patient launch context")
                if rtype not in ("Practitioner", "Organization"):
                    out.append(R.patient_id == p.patient_id)
            if rtype not in CONSENT_EXEMPT and not glass:
                out += self._consent_clauses(R, denied, allowed)
            return out

        return clauses

    def _consent_clauses(
        self, R: Any, denied: set[str], allowed: set[str] | None
    ) -> list[ColumnElement[bool]]:
        out: list[ColumnElement[bool]] = []
        if denied:
            out.append(or_(R.patient_id.is_(None), R.patient_id.notin_(denied)))
        if allowed is not None:
            own = [self.principal.patient_id] if self.principal.patient_id else []
            out.append(or_(R.patient_id.is_(None), R.patient_id.in_(allowed | set(own))))
        return out

    def consent_clauses(self, R: Any) -> list[ColumnElement[bool]]:
        """Consent-only SQL restriction (no role/scope), e.g. for history queries."""
        if self._can_break_glass():
            return []
        denied, allowed = self._denied_or_allowed_patients()
        return self._consent_clauses(R, denied, allowed)

    def row_allowed(self, rtype: str, row_patient_id: str | None) -> bool:
        try:
            self.check("read", rtype, row_patient_id)
        except FhirError:
            return False
        return True

    def require_authenticated(self) -> None:
        if not self.principal.subject:
            raise unauthorized("Authentication required")


__all__ = ["AccessPolicy", "and_", "split_reference"]
