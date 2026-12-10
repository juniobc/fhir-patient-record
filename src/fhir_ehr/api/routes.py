"""REST routes."""

from __future__ import annotations

import contextlib
import secrets
from typing import Annotated, Any

import jwt  # noqa: F401  (re-exported for typing of key resolvers)
from fastapi import APIRouter, Depends, Form, Header, Request, Response
from sqlalchemy import text

from fhir_ehr.api import metadata
from fhir_ehr.api.deps import (
    fhir_response,
    get_principal,
    json_body,
    operate,
    resource_headers,
)
from fhir_ehr.deid import providers
from fhir_ehr.deid.anonymize import Deidentifier
from fhir_ehr.fhir import resources as R
from fhir_ehr.fhir import validation
from fhir_ehr.fhir.bundle import process_bundle
from fhir_ehr.fhir.errors import FhirError, invalid, not_found, operation_outcome
from fhir_ehr.fhir.store import Stored
from fhir_ehr.ingest import IngestError, ingest
from fhir_ehr.ips import build_ips
from fhir_ehr.mapping import hl7v2, legacy_csv
from fhir_ehr.security.demo import DEFAULT_SCOPE, DEMO_USERS
from fhir_ehr.security.principal import Principal
from fhir_ehr.security.roles import role_allows
from fhir_ehr.security.scopes import is_resource_scope
from fhir_ehr.security.tokens import issue_token
from fhir_ehr.terminology import data as tdata
from fhir_ehr.terminology import service as terminology

router = APIRouter()
Auth = Annotated[Principal, Depends(get_principal)]
Body = Annotated[Any, Depends(json_body)]


def _pairs(request: Request) -> list[tuple[str, str]]:
    return list(request.query_params.multi_items())


def _prefer(request: Request) -> str:
    pref = request.headers.get("prefer", "")
    for part in pref.replace(",", ";").split(";"):
        part = part.strip()
        if part.startswith("return="):
            return part.split("=", 1)[1]
    return "representation"


def _check_type(rtype: str) -> None:
    if rtype not in R.SUPPORTED_TYPES:
        raise FhirError(404, "not-supported", f"Resource type '{rtype}' is not supported")


def _write_response(request: Request, s: Stored, base_url: str) -> Response:
    rtype, rid = s.resource["resourceType"], s.resource["id"]
    headers = resource_headers(s)
    status = 201 if s.created else 200
    if s.created:
        headers["Location"] = f"{base_url}/{rtype}/{rid}/_history/{s.version_id}"
    prefer = _prefer(request)
    if prefer == "minimal":
        return fhir_response(None, status, headers)
    if prefer == "OperationOutcome":
        outcome = operation_outcome(f"{rtype}/{rid} saved (version {s.version_id})")
        outcome["issue"] += s.warnings or []
        return fhir_response(outcome, status, headers)
    return fhir_response(s.resource, status, headers)


# ------------------------------------------------------------------ open endpoints


@router.get("/metadata", tags=["Server"], summary="CapabilityStatement")
def get_metadata(request: Request) -> Response:
    return fhir_response(metadata.capability_statement(request.app.state.settings))


@router.get("/.well-known/smart-configuration", tags=["Auth"], summary="SMART configuration")
def smart_config(request: Request) -> Response:
    return Response(
        content=__import__("json").dumps(metadata.smart_configuration(request.app.state.settings)),
        media_type="application/json",
    )


@router.get("/health", tags=["Server"], summary="Liveness")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready", tags=["Server"], summary="Readiness (database reachable)")
def ready(request: Request) -> dict[str, str]:
    with request.app.state.session_factory() as session:
        session.execute(text("SELECT 1"))
    return {"status": "ready"}


@router.post("/auth/token", tags=["Auth"], summary="Demo token endpoint (development only)")
def token_endpoint(
    request: Request,
    grant_type: Annotated[str, Form()],
    password: Annotated[str, Form()] = "",
    username: Annotated[str, Form()] = "",
    client_id: Annotated[str, Form()] = "",
    client_secret: Annotated[str, Form()] = "",
    scope: Annotated[str, Form()] = "",
    patient: Annotated[str, Form()] = "",
) -> Response:
    settings = request.app.state.settings
    if settings.auth_mode != "builtin" or not settings.enable_demo_auth:
        raise FhirError(404, "not-found", "The demo token endpoint is disabled")
    secret = settings.demo_password.get_secret_value()
    if grant_type == "password":
        who, supplied = username, password
    elif grant_type == "client_credentials":
        who, supplied = client_id, client_secret
    else:
        return _oauth_error("unsupported_grant_type", 400)
    user = DEMO_USERS.get(who)
    if user is None or not secrets.compare_digest(supplied.encode(), secret.encode()):
        return _oauth_error("invalid_client" if grant_type != "password" else "invalid_grant", 401)
    if (grant_type == "client_credentials") != (user.context == "system"):
        return _oauth_error("unauthorized_client", 400)
    patient_id: str | None = None
    if user.context == "patient":
        if not patient:
            return _oauth_error("invalid_request", 400, "patient launch context required")
        with request.app.state.session_factory() as session:
            from fhir_ehr.db import ResourceRow

            row = session.get(ResourceRow, ("Patient", patient))
            if row is None or row.deleted:
                return _oauth_error("invalid_request", 400, "unknown patient")
        patient_id = patient
    requested = scope.split() or DEFAULT_SCOPE[user.context].split()
    granted = [s for s in requested if not is_resource_scope(s) or s.startswith(f"{user.context}/")]
    token, ttl = issue_token(
        settings,
        subject=user.username,
        roles=list(user.roles),
        scope=" ".join(granted),
        patient=patient_id,
        practitioner=user.practitioner,
        organization=user.organization,
    )
    body: dict[str, Any] = {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": ttl,
        "scope": " ".join(granted),
    }
    if patient_id:
        body["patient"] = patient_id
    return Response(
        content=__import__("json").dumps(body),
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


def _oauth_error(code: str, status: int, desc: str | None = None) -> Response:
    body = {"error": code, **({"error_description": desc} if desc else {})}
    return Response(
        content=__import__("json").dumps(body), status_code=status, media_type="application/json"
    )


# -------------------------------------------------------------------- terminology


@router.get("/ValueSet/$expand", tags=["Terminology"], summary="Expand a value set")
def vs_expand(url: str | None = None, filter: str | None = None) -> Response:
    vs_id = terminology.vs_id_from_url(url or "")
    if vs_id is None:
        raise not_found("ValueSet", url or "")
    return fhir_response(terminology.expand(vs_id, filter))


@router.get(
    "/ValueSet/$validate-code", tags=["Terminology"], summary="Validate a code in a value set"
)
def vs_validate(url: str, code: str, system: str | None = None) -> Response:
    vs_id = terminology.vs_id_from_url(url)
    if vs_id is None:
        raise not_found("ValueSet", url)
    ok, display = terminology.validate_code(vs_id, system, code)
    params: list[dict[str, Any]] = [{"name": "result", "valueBoolean": ok}]
    if display:
        params.append({"name": "display", "valueString": display})
    return fhir_response({"resourceType": "Parameters", "parameter": params})


@router.get("/CodeSystem/$lookup", tags=["Terminology"], summary="Look up a code")
def cs_lookup(system: str, code: str) -> Response:
    display = terminology.lookup(system, code)
    if display is None:
        raise not_found("CodeSystem", f"{system}|{code}")
    return fhir_response(
        {
            "resourceType": "Parameters",
            "parameter": [
                {"name": "name", "valueString": system},
                {"name": "display", "valueString": display},
            ],
        }
    )


@router.get("/ValueSet/{vs_id}", tags=["Terminology"], summary="Read a value set definition")
def vs_read(vs_id: str) -> Response:
    if vs_id not in tdata.VALUE_SETS:
        raise not_found("ValueSet", vs_id)
    return fhir_response(terminology.value_set_resource(vs_id))


# ------------------------------------------------------------- patient operations


@router.get("/Patient/{pid}/$everything", tags=["Patient"], summary="Patient compartment")
def everything(
    pid: str,
    request: Request,
    who: Auth,
    _count: int = 100,
    _offset: int = 0,
    _type: str | None = None,
    _since: str | None = None,
) -> Response:
    types = [t for t in (_type or "").split(",") if t] or None
    bundle = operate(
        request,
        who,
        "operation",
        "Patient",
        lambda svc: svc.everything(pid, types=types, since=_since, count=_count, offset=_offset),
        target=("Patient", pid),
    )
    return fhir_response(bundle)


@router.get(
    "/Patient/{pid}/$summary",
    tags=["Patient"],
    summary="International Patient Summary (IPS) document",
)
def summary(pid: str, request: Request, who: Auth) -> Response:
    base = request.app.state.settings.base_url

    def run(svc: Any) -> dict[str, Any]:
        docs = svc.compartment_documents(pid, "summary")
        return build_ips(docs, pid, base)

    return fhir_response(
        operate(request, who, "operation", "Patient", run, target=("Patient", pid))
    )


@router.get(
    "/Patient/{pid}/$deidentify",
    tags=["Patient"],
    summary="De-identified (pseudonymised or anonymised) copy of the record",
)
def deidentify(pid: str, request: Request, who: Auth, mode: str = "pseudonymize") -> Response:
    if mode not in ("pseudonymize", "anonymize"):
        raise invalid("mode must be 'pseudonymize' or 'anonymize'")
    settings = request.app.state.settings

    def run(svc: Any) -> dict[str, Any]:
        docs = svc.compartment_documents(pid, "deidentify")
        deid = Deidentifier(settings.pseudonym_key.get_secret_value().encode(), mode)  # type: ignore[arg-type]
        out = deid.deidentify_documents(docs, pid)
        return {
            "resourceType": "Bundle",
            "type": "collection",
            "entry": [{"resource": r} for r in out],
        }

    return fhir_response(
        operate(request, who, "operation", "Patient", run, target=("Patient", pid))
    )


# ------------------------------------------------------------------------ conversion


@router.post(
    "/$convert-hl7v2",
    tags=["Mapping"],
    summary="Convert an HL7 v2 ADT^A01 / ORU^R01 message to a FHIR transaction Bundle",
)
async def convert_hl7v2(request: Request, who: Auth) -> Response:
    """Stateless: nothing is stored. POST the raw message as ``text/plain``; process the
    returned Bundle with ``POST /`` to import it."""
    if not who.has_role("clinician", "system"):
        raise FhirError(403, "forbidden", "Conversion requires a clinician or system role")
    raw = (await request.body()).decode("utf-8", errors="replace")
    try:
        result = hl7v2.convert(raw)
    except hl7v2.Hl7Error as exc:
        raise invalid(str(exc)) from exc
    resp = fhir_response(result.bundle)
    if result.warnings:
        resp.headers["X-Conversion-Warnings"] = " | ".join(result.warnings)[:2000]
    return resp


@router.post(
    "/$convert-legacy-csv",
    tags=["Mapping"],
    summary="Convert legacy patients/exams CSV (semicolon separated) to a Bundle",
)
def convert_legacy_csv(who: Auth, body: Body) -> Response:
    if not who.has_role("clinician", "system"):
        raise FhirError(403, "forbidden", "Conversion requires a clinician or system role")
    if (
        not isinstance(body, dict)
        or not isinstance(body.get("patients"), str)
        or not isinstance(body.get("exams"), str)
    ):
        raise invalid('Body must be {"patients": "<csv>", "exams": "<csv>"}')
    bundle, warnings = legacy_csv.convert(body["patients"], body["exams"])
    resp = fhir_response(bundle)
    if warnings:
        resp.headers["X-Conversion-Warnings"] = " | ".join(warnings)[:2000]
    return resp


@router.post(
    "/$ingest",
    tags=["Mapping"],
    summary="Read a document (FHIR, CDA, HL7 v2, PDF, text; any language) into a draft Bundle",
)
async def ingest_document(
    request: Request,
    who: Auth,
    x_filename: Annotated[str | None, Header()] = None,
) -> Response:
    """Stateless and read-only: nothing is stored. POST the raw document (set ``Content-Type``,
    optionally ``X-Filename``). Returns a *draft* transaction Bundle; review it, then submit it
    with ``POST /``. Free text and PDFs go through the configured language model (local or hosted,
    see README); hosted models are refused unless ``EHR_INGEST_ALLOW_REMOTE_LLM`` is set because the
    document is identifiable. Machine-extracted resources are tagged and marked unconfirmed."""
    if not who.has_role("clinician", "system"):
        raise FhirError(403, "forbidden", "Ingestion requires a clinician or system role")
    settings = request.app.state.settings
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > settings.ingest_max_bytes:
        raise FhirError(413, "too-costly", "Document is too large")
    data = await request.body()
    if len(data) > settings.ingest_max_bytes:
        raise FhirError(413, "too-costly", "Document is too large")
    llm = None
    vision = None
    with contextlib.suppress(providers.LLMNotConfigured):
        llm = providers.from_env()
        vision = providers.vision_from_env()
    if llm is not None and not providers.env_is_local() and not settings.ingest_allow_remote_llm:
        llm = vision = None  # structured formats still work, free text is refused below
        remote_refused = True
    else:
        remote_refused = False
    try:
        result = ingest(
            data,
            filename=x_filename,
            content_type=request.headers.get("content-type"),
            llm=llm,
            vision=vision,
        )
    except IngestError as exc:
        if remote_refused and exc.status == 501:
            raise FhirError(
                403,
                "forbidden",
                "A hosted model is configured but the document is identifiable; "
                "set EHR_INGEST_ALLOW_REMOTE_LLM=true to allow it, or use a local model",
            ) from exc
        raise FhirError(exc.status, "processing", str(exc)) from exc
    resp = fhir_response(result.bundle)
    resp.headers["X-Ingest-Source"] = result.kind
    if result.language:
        resp.headers["X-Ingest-Language"] = result.language
    resp.headers["X-Ingest-Review"] = "required" if result.machine_extracted else "recommended"
    if result.warnings:
        resp.headers["X-Conversion-Warnings"] = " | ".join(result.warnings)[:2000]
    return resp


# ------------------------------------------------------------------------- system


@router.post("/", tags=["Bundle"], summary="Process a batch or transaction Bundle")
def post_bundle(request: Request, who: Auth, body: Body) -> Response:
    if not isinstance(body, dict) or body.get("resourceType") != "Bundle":
        raise invalid("The base endpoint accepts a Bundle")
    result = operate(request, who, "batch", None, lambda svc: process_bundle(svc, body))
    return fhir_response(result)


@router.get("/_history", tags=["History"], summary="System-wide history")
def system_history(
    request: Request, who: Auth, _count: int = 20, _offset: int = 0, _since: str | None = None
) -> Response:
    return fhir_response(
        operate(
            request,
            who,
            "history",
            None,
            lambda svc: svc.history(None, None, since=_since, count=_count, offset=_offset),
        )
    )


@router.get("/{rtype}/_history", tags=["History"], summary="Type history")
def type_history(
    rtype: str,
    request: Request,
    who: Auth,
    _count: int = 20,
    _offset: int = 0,
    _since: str | None = None,
) -> Response:
    _check_type(rtype)
    return fhir_response(
        operate(
            request,
            who,
            "history",
            rtype,
            lambda svc: svc.history(rtype, None, since=_since, count=_count, offset=_offset),
        )
    )


@router.get("/{rtype}/{rid}/_history", tags=["History"], summary="Instance history")
def instance_history(
    rtype: str,
    rid: str,
    request: Request,
    who: Auth,
    _count: int = 20,
    _offset: int = 0,
    _since: str | None = None,
) -> Response:
    _check_type(rtype)
    return fhir_response(
        operate(
            request,
            who,
            "history",
            rtype,
            lambda svc: svc.history(rtype, rid, since=_since, count=_count, offset=_offset),
            target=(rtype, rid),
        )
    )


@router.get("/{rtype}/{rid}/_history/{vid}", tags=["History"], summary="Read a specific version")
def vread(rtype: str, rid: str, vid: int, request: Request, who: Auth) -> Response:
    _check_type(rtype)
    s = operate(
        request, who, "vread", rtype, lambda svc: svc.vread(rtype, rid, vid), target=(rtype, rid)
    )
    return fhir_response(s.resource, 200, resource_headers(s))


# ------------------------------------------------------------------- type level


@router.get("/{rtype}", tags=["Resources"], summary="Search")
def search(
    rtype: str, request: Request, who: Auth, prefer: Annotated[str | None, Header()] = None
) -> Response:
    _check_type(rtype)
    q = request.url.query
    lenient = prefer is not None and "handling=lenient" in prefer
    pairs = _pairs(request)
    return fhir_response(
        operate(
            request,
            who,
            "search",
            rtype,
            lambda svc: svc.search(rtype, pairs, self_query=q, lenient=lenient),
            query=q,
        )
    )


@router.post(
    "/{rtype}/$validate", tags=["Resources"], summary="Validate a resource without storing it"
)
def validate_resource(rtype: str, who: Auth, body: Body) -> Response:
    """Structure, required bindings and invariants; returns an ``OperationOutcome``."""
    _check_type(rtype)
    if not role_allows(who.roles, "create", rtype):
        raise FhirError(403, "forbidden", f"Role(s) {sorted(who.roles)} may not write {rtype}")
    if not isinstance(body, dict) or body.get("resourceType") != rtype:
        raise invalid(f"Body must be a {rtype} resource", ["resourceType"])
    issues = validation.validate(body)
    if not issues:
        return fhir_response(operation_outcome("All OK"))
    errors = any(i["severity"] == "error" for i in issues)
    return fhir_response(
        {"resourceType": "OperationOutcome", "issue": issues}, 200 if not errors else 422
    )


@router.post("/{rtype}/_search", tags=["Resources"], summary="Search (form-encoded POST)")
async def search_post(rtype: str, request: Request, who: Auth) -> Response:
    _check_type(rtype)
    form = await request.form()
    pairs = [(k, str(v)) for k, v in form.multi_items()] + _pairs(request)
    from urllib.parse import urlencode

    q = urlencode(pairs)
    return fhir_response(
        operate(
            request,
            who,
            "search",
            rtype,
            lambda svc: svc.search(rtype, pairs, self_query=q),
            query=q,
        )
    )


@router.post("/{rtype}", tags=["Resources"], summary="Create", status_code=201)
def create(
    rtype: str,
    request: Request,
    who: Auth,
    body: Body,
    if_none_exist: Annotated[str | None, Header(alias="If-None-Exist")] = None,
) -> Response:
    _check_type(rtype)
    if not isinstance(body, dict) or body.get("resourceType") != rtype:
        raise invalid(f"Body must be a {rtype} resource", ["resourceType"])
    s = operate(
        request, who, "create", rtype, lambda svc: svc.create(body, if_none_exist=if_none_exist)
    )
    return _write_response(request, s, request.app.state.settings.base_url)


@router.put("/{rtype}", tags=["Resources"], summary="Conditional update")
def conditional_update(rtype: str, request: Request, who: Auth, body: Body) -> Response:
    _check_type(rtype)
    q = request.url.query
    if not q:
        raise invalid("Conditional update needs search parameters (or use PUT [type]/[id])")
    if not isinstance(body, dict) or body.get("resourceType") != rtype:
        raise invalid(f"Body must be a {rtype} resource", ["resourceType"])
    s = operate(
        request, who, "update", rtype, lambda svc: svc.update_conditional(rtype, q, body), query=q
    )
    return _write_response(request, s, request.app.state.settings.base_url)


@router.delete("/{rtype}", tags=["Resources"], summary="Conditional delete")
def conditional_delete(rtype: str, request: Request, who: Auth) -> Response:
    _check_type(rtype)
    q = request.url.query
    if not q:
        raise invalid("Conditional delete needs search parameters")
    operate(request, who, "delete", rtype, lambda svc: svc.delete_conditional(rtype, q), query=q)
    return Response(status_code=204)


# ----------------------------------------------------------------- instance level


@router.get("/{rtype}/{rid}", tags=["Resources"], summary="Read")
def read(
    rtype: str,
    rid: str,
    request: Request,
    who: Auth,
    if_none_match: Annotated[str | None, Header(alias="If-None-Match")] = None,
) -> Response:
    _check_type(rtype)
    s = operate(request, who, "read", rtype, lambda svc: svc.read(rtype, rid), target=(rtype, rid))
    headers = resource_headers(s)
    if if_none_match and if_none_match.strip() == s.etag:
        return Response(status_code=304, headers=headers)
    return fhir_response(s.resource, 200, headers)


@router.put(
    "/{rtype}/{rid}", tags=["Resources"], summary="Update (If-Match for optimistic locking)"
)
def update(
    rtype: str,
    rid: str,
    request: Request,
    who: Auth,
    body: Body,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> Response:
    _check_type(rtype)
    if not isinstance(body, dict):
        raise invalid("Body must be a JSON object")
    s = operate(
        request,
        who,
        "update",
        rtype,
        lambda svc: svc.update(rtype, rid, body, if_match=if_match),
        target=(rtype, rid),
    )
    return _write_response(request, s, request.app.state.settings.base_url)


@router.patch("/{rtype}/{rid}", tags=["Resources"], summary="JSON Patch (RFC 6902)")
def patch(
    rtype: str,
    rid: str,
    request: Request,
    who: Auth,
    body: Body,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> Response:
    _check_type(rtype)
    if not isinstance(body, list):
        raise invalid("PATCH body must be a JSON Patch array (application/json-patch+json)")
    s = operate(
        request,
        who,
        "update",
        rtype,
        lambda svc: svc.patch(rtype, rid, body, if_match=if_match),
        target=(rtype, rid),
    )
    return _write_response(request, s, request.app.state.settings.base_url)


@router.delete(
    "/{rtype}/{rid}", tags=["Resources"], summary="Delete (soft; history is kept)", status_code=204
)
def delete(
    rtype: str,
    rid: str,
    request: Request,
    who: Auth,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> Response:
    _check_type(rtype)
    operate(
        request,
        who,
        "delete",
        rtype,
        lambda svc: svc.delete(rtype, rid, if_match=if_match),
        target=(rtype, rid),
    )
    return Response(status_code=204)


# registered last so that it cannot shadow /{type}/{id}/_history
@router.get("/Patient/{pid}/{rtype}", tags=["Patient"], summary="Compartment search")
def compartment_search(pid: str, rtype: str, request: Request, who: Auth) -> Response:
    _check_type(rtype)
    param = "patient" if rtype != "Patient" else "_id"
    pairs = [*_pairs(request), (param, pid)]
    q = request.url.query
    return fhir_response(
        operate(
            request,
            who,
            "search",
            rtype,
            lambda svc: svc.search(rtype, pairs, self_query=q),
            query=q,
        )
    )
