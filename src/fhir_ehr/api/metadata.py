"""CapabilityStatement and SMART configuration."""

from __future__ import annotations

from typing import Any

from fhir_ehr import __version__
from fhir_ehr.config import Settings
from fhir_ehr.fhir import resources as R
from fhir_ehr.fhir.searchparams import SEARCH_PARAMS
from fhir_ehr.fhir.util import fhir_instant, utcnow

_TYPE = {"Patient": "http://hl7.org/fhir/StructureDefinition/Patient"}


def capability_statement(settings: Settings) -> dict[str, Any]:
    resources = []
    for rtype in R.SUPPORTED_TYPES:
        writable = rtype in R.WRITABLE_TYPES
        interactions = ["read", "vread", "search-type", "history-instance", "history-type"]
        if writable:
            interactions += ["create", "update", "patch", "delete"]
        entry: dict[str, Any] = {
            "type": rtype,
            "interaction": [{"code": c} for c in interactions],
            "versioning": "versioned",
            "readHistory": True,
            "updateCreate": settings.allow_update_as_create and writable,
            "conditionalCreate": writable,
            "conditionalUpdate": writable,
            "conditionalDelete": "single" if writable else "not-supported",
            "searchInclude": ["*"],
            "searchRevInclude": ["*"],
            "searchParam": [
                {"name": p.name, "type": p.type, "documentation": f"{rtype}.{' | '.join(p.paths)}"}
                for p in SEARCH_PARAMS.get(rtype, [])
            ],
        }
        if rtype == "Patient":
            entry["operation"] = [
                {
                    "name": "everything",
                    "definition": "http://hl7.org/fhir/OperationDefinition/Patient-everything",
                },
                {
                    "name": "summary",
                    "definition": "http://hl7.org/fhir/uv/ips/OperationDefinition/summary",
                },
                {
                    "name": "deidentify",
                    "definition": f"{settings.base_url}/OperationDefinition/deidentify",
                },
            ]
        resources.append(entry)
    return {
        "resourceType": "CapabilityStatement",
        "status": "active",
        "date": fhir_instant(utcnow()),
        "publisher": "fhir-patient-record (open source, synthetic data only)",
        "kind": "instance",
        "software": {"name": "fhir-patient-record", "version": __version__},
        "implementation": {
            "description": "FHIR patient record server - NOT FOR CLINICAL USE",
            "url": settings.base_url,
        },
        "fhirVersion": "4.0.1",
        "format": ["application/fhir+json", "json"],
        "rest": [
            {
                "mode": "server",
                "security": {
                    "cors": False,
                    "service": [
                        {
                            "coding": [
                                {
                                    "system": "http://terminology.hl7.org/CodeSystem/restful-security-service",
                                    "code": "SMART-on-FHIR",
                                }
                            ]
                        }
                    ],
                    "description": "Bearer JWT; SMART v1/v2 scopes; role + Consent enforcement; "
                    "all "
                    "access audited as AuditEvent.",
                },
                "resource": resources,
                "interaction": [
                    {"code": "transaction"},
                    {"code": "batch"},
                    {"code": "history-system"},
                ],
                "operation": [
                    {
                        "name": "expand",
                        "definition": "http://hl7.org/fhir/OperationDefinition/ValueSet-expand",
                    },
                    {
                        "name": "validate-code",
                        "definition": "http://hl7.org/fhir/OperationDefinition/ValueSet-validate-code",
                    },
                    {
                        "name": "lookup",
                        "definition": "http://hl7.org/fhir/OperationDefinition/CodeSystem-lookup",
                    },
                ],
            }
        ],
    }


def smart_configuration(settings: Settings) -> dict[str, Any]:
    base = settings.base_url
    return {
        "issuer": settings.oidc_issuer or settings.jwt_issuer,
        "token_endpoint": f"{base}/auth/token",
        "grant_types_supported": ["password", "client_credentials"],
        "token_endpoint_auth_methods_supported": ["client_secret_post"],
        "scopes_supported": [
            "openid",
            "fhirUser",
            "launch/patient",
            "patient/*.rs",
            "user/*.cruds",
            "system/*.cruds",
        ],
        "response_types_supported": ["token"],
        "capabilities": [
            "permission-v1",
            "permission-v2",
            "context-standalone-patient",
            "client-confidential-symmetric",
        ],
        "code_challenge_methods_supported": [],
        "note": "Demo authorisation server for development. In production set EHR_AUTH_MODE=oidc "
        "and use your identity provider.",
    }
