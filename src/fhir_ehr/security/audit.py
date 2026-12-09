"""AuditEvent + Provenance recording."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from fhir_ehr.config import Settings
from fhir_ehr.fhir.store import Store
from fhir_ehr.fhir.util import fhir_instant, utcnow
from fhir_ehr.security.principal import Principal

_ACTION = {
    "read": "R",
    "vread": "R",
    "history": "R",
    "search": "E",
    "create": "C",
    "update": "U",
    "delete": "D",
    "operation": "E",
    "batch": "E",
}
_SUBTYPE = {
    "read": "read",
    "vread": "vread",
    "history": "history-instance",
    "search": "search-type",
    "create": "create",
    "update": "update",
    "delete": "delete",
    "operation": "operation",
    "batch": "transaction",
}


@dataclass
class Touched:
    rtype: str
    rid: str
    patient_id: str | None


def _agent(principal: Principal) -> dict[str, Any]:
    who: dict[str, Any]
    if principal.practitioner_id:
        who = {"reference": f"Practitioner/{principal.practitioner_id}"}
    elif principal.patient_id and principal.has_role("patient"):
        who = {"reference": f"Patient/{principal.patient_id}"}
    else:
        who = {
            "identifier": {"system": "urn:fhir-patient-record:subject", "value": principal.subject}
        }
    agent: dict[str, Any] = {
        "type": {
            "coding": [
                {
                    "system": "http://terminology.hl7.org/CodeSystem/extra-security-role-type",
                    "code": "humanuser" if principal.roles - {"system"} else "dataprocessor",
                }
            ]
        },
        "who": who,
        "requestor": True,
    }
    if principal.client_ip:
        agent["network"] = {"address": principal.client_ip, "type": "2"}
    return agent


def build_audit_event(
    principal: Principal,
    *,
    interaction: str,
    outcome: str,
    outcome_desc: str | None,
    rtype: str | None,
    entities: list[Touched],
    patient_id: str | None,
    query: str | None,
    break_glass: bool,
    settings: Settings,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "resourceType": "AuditEvent",
        "type": {
            "system": "http://terminology.hl7.org/CodeSystem/audit-event-type",
            "code": "rest",
            "display": "Restful Operation",
        },
        "subtype": [
            {
                "system": "http://hl7.org/fhir/restful-interaction",
                "code": _SUBTYPE.get(interaction, interaction),
            }
        ],
        "action": _ACTION.get(interaction, "E"),
        "recorded": fhir_instant(utcnow()),
        "outcome": outcome,
        "agent": [_agent(principal)],
        "source": {"site": settings.base_url, "observer": {"display": "fhir-patient-record"}},
        "entity": [],
    }
    if outcome_desc:
        event["outcomeDesc"] = outcome_desc[:500]
    if break_glass:
        event["purposeOfEvent"] = [
            {
                "coding": [
                    {
                        "system": "http://terminology.hl7.org/CodeSystem/v3-ActReason",
                        "code": "BTG",
                        "display": "break the glass",
                    }
                ],
                "text": (principal.break_glass_reason or "")[:200],
            }
        ]
    entities_json: list[dict[str, Any]] = []
    for t in entities[:50]:
        entities_json.append(
            {
                "what": {"reference": f"{t.rtype}/{t.rid}"},
                "type": {
                    "system": "http://terminology.hl7.org/CodeSystem/audit-entity-type",
                    "code": "2",
                    "display": "System Object",
                },
            }
        )
    if patient_id and not any(
        e["what"]["reference"] == f"Patient/{patient_id}" for e in entities_json
    ):
        entities_json.insert(
            0,
            {
                "what": {"reference": f"Patient/{patient_id}"},
                "type": {
                    "system": "http://terminology.hl7.org/CodeSystem/audit-entity-type",
                    "code": "1",
                    "display": "Person",
                },
            },
        )
    if query:
        q = {
            "type": {
                "system": "http://terminology.hl7.org/CodeSystem/audit-entity-type",
                "code": "2",
                "display": "System Object",
            },
            "description": f"{rtype or ''}?{query}"[:500],
            "query": base64.b64encode(query.encode()).decode(),
        }
        entities_json.append(q)
    event["entity"] = entities_json
    if not event["entity"]:
        del event["entity"]
    return event


class Auditor:
    """Writes AuditEvents. Success events share the caller's transaction; failures use their own."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def record(
        self,
        session: Session,
        principal: Principal,
        *,
        interaction: str,
        rtype: str | None,
        touched: list[Touched],
        query: str | None,
        outcome: str = "0",
        outcome_desc: str | None = None,
        patient_hint: str | None = None,
        break_glass: bool = False,
    ) -> None:
        store = Store(session, self.settings)
        by_patient: dict[str | None, list[Touched]] = {}
        for t in touched:
            by_patient.setdefault(t.patient_id, []).append(t)
        if patient_hint and patient_hint not in by_patient:
            by_patient[patient_hint] = []
        if not by_patient:
            by_patient[None] = []
        for pid, items in list(by_patient.items())[:25]:
            ev = build_audit_event(
                principal,
                interaction=interaction,
                outcome=outcome,
                outcome_desc=outcome_desc,
                rtype=rtype,
                entities=items,
                patient_id=pid,
                query=query,
                break_glass=break_glass,
                settings=self.settings,
            )
            store.create_system(ev)


def provenance_for(
    principal: Principal, rtype: str, rid: str, version: int, activity: str
) -> dict[str, Any]:
    return {
        "resourceType": "Provenance",
        "target": [{"reference": f"{rtype}/{rid}/_history/{version}"}],
        "recorded": fhir_instant(utcnow()),
        "activity": {
            "coding": [
                {
                    "system": "http://terminology.hl7.org/CodeSystem/v3-DataOperation",
                    "code": activity,
                }
            ]
        },
        "agent": [{"who": _agent(principal)["who"]}],
    }
