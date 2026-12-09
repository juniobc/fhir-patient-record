"""Bundle processing: ``batch`` and ``transaction`` (atomic, with urn:uuid resolution)."""

from __future__ import annotations

import copy
import json
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from fhir_ehr.fhir.errors import FhirError, invalid, operation_outcome
from fhir_ehr.fhir.util import split_reference, walk_references
from fhir_ehr.service import FhirService

_ORDER = {"DELETE": 0, "POST": 1, "PUT": 2, "PATCH": 2, "GET": 3}


def _response(
    status: int,
    stored: Any = None,
    location: str | None = None,
    outcome: dict[str, Any] | None = None,
) -> dict[str, Any]:
    r: dict[str, Any] = {"status": f"{status}"}
    if location:
        r["location"] = location
    if stored is not None:
        r["etag"] = stored.etag
        r["lastModified"] = stored.resource["meta"]["lastUpdated"]
    if outcome is not None:
        r["outcome"] = outcome
    return r


def _error_entry(err: FhirError) -> dict[str, Any]:
    return {"response": {"status": str(err.status), "outcome": err.outcome()}}


def _parse_url(url: str) -> tuple[list[str], str]:
    parts = urlsplit(url)
    return [p for p in parts.path.split("/") if p], parts.query


def _execute(svc: FhirService, entry: dict[str, Any]) -> dict[str, Any]:
    """Run one entry through the same service API as the REST routes."""
    req = entry.get("request") or {}
    method = str(req.get("method", "")).upper()
    url = req.get("url")
    if method not in _ORDER or not isinstance(url, str):
        raise invalid("Each entry needs request.method (GET/POST/PUT/PATCH/DELETE) and request.url")
    segs, query = _parse_url(url)
    if not segs:
        raise invalid(f"Invalid request.url '{url}'")
    rtype = segs[0]
    resource = entry.get("resource")
    base = svc.settings.base_url
    if method == "POST":
        if not isinstance(resource, dict):
            raise invalid("POST entries need a resource")
        if resource.get("resourceType") != rtype:
            raise invalid(f"Entry url {url!r} does not match resourceType")
        s = svc.create(resource, if_none_exist=req.get("ifNoneExist"))
        return {
            "response": _response(
                201 if s.created else 200,
                s,
                f"{base}/{rtype}/{s.resource['id']}/_history/{s.version_id}",
            )
        }
    if method == "PUT":
        if not isinstance(resource, dict):
            raise invalid("PUT entries need a resource")
        if len(segs) == 1:
            s = svc.update_conditional(rtype, query, resource)
        else:
            s = svc.update(rtype, segs[1], resource, if_match=req.get("ifMatch"))
        return {
            "response": _response(
                201 if s.created else 200,
                s,
                f"{base}/{rtype}/{s.resource['id']}/_history/{s.version_id}",
            )
        }
    if method == "PATCH":
        if len(segs) != 2 or (
            not isinstance(resource, list) and not isinstance(entry.get("resource"), dict)
        ):
            raise invalid(
                "PATCH entries need Type/id and a JSON Patch array (Binary not supported)"
            )
        raise FhirError(
            501, "not-supported", "PATCH inside Bundles is not supported; use REST PATCH"
        )
    if method == "DELETE":
        if len(segs) == 1:
            svc.delete_conditional(rtype, query)
        else:
            svc.delete(rtype, segs[1], if_match=req.get("ifMatch"))
        return {"response": {"status": "204"}}
    # GET
    if len(segs) >= 2:
        s = svc.read(rtype, segs[1])
        return {"resource": s.resource, "response": _response(200, s)}
    pairs = parse_qsl(query, keep_blank_values=True)
    return {"resource": svc.search(rtype, pairs, self_query=query), "response": {"status": "200"}}


def _resolve_references(
    entries: list[dict[str, Any]], svc: FhirService, mapping: dict[str, str]
) -> None:
    for e in entries:
        res = e.get("resource")
        if not isinstance(res, dict):
            continue
        for container, key in walk_references(res):
            ref = container[key]
            if ref in mapping:
                container[key] = mapping[ref]
            elif "?" in ref and not ref.startswith("urn:"):
                rtype, _, q = ref.partition("?")
                ids = svc.store.find_ids(rtype, q)
                if len(ids) != 1:
                    raise FhirError(
                        412 if ids else 404,
                        "multiple-matches" if ids else "not-found",
                        f"Conditional reference '{ref}' matched {len(ids)} resources",
                    )
                container[key] = f"{rtype}/{ids[0]}"


def process_bundle(svc: FhirService, bundle: dict[str, Any]) -> dict[str, Any]:
    btype = bundle.get("type")
    if btype not in ("batch", "transaction"):
        raise invalid(
            "Only Bundle.type 'batch' or 'transaction' can be POSTed to the base endpoint",
            ["Bundle.type"],
        )
    entries: list[dict[str, Any]] = copy.deepcopy(bundle.get("entry", []))
    if len(entries) > svc.settings.max_bundle_entries:
        raise FhirError(
            413,
            "too-costly",
            f"Bundle has {len(entries)} entries; the limit is {svc.settings.max_bundle_entries}",
        )
    if btype == "batch":
        batch_results: list[dict[str, Any]] = []
        for entry in entries:
            try:
                with svc.ctx.session.begin_nested():
                    batch_results.append(_execute(svc, entry))
            except FhirError as err:
                batch_results.append(_error_entry(err))
        return {"resourceType": "Bundle", "type": "batch-response", "entry": batch_results}

    # ---- transaction: atomic; DELETE, POST, PUT, GET order; urn:uuid resolution
    for i, e in enumerate(entries):
        req = e.get("request") or {}
        if str(req.get("method", "")).upper() not in _ORDER:
            raise invalid(f"entry[{i}]: invalid request.method", [f"Bundle.entry[{i}].request"])
    order = sorted(enumerate(entries), key=lambda t: _ORDER[str(t[1]["request"]["method"]).upper()])
    # fullUrl (urn:uuid) -> "Type/id", filled in as entries are created
    mapping: dict[str, str] = {}
    for _i, e in order:
        full_url = e.get("fullUrl")
        if (
            isinstance(full_url, str)
            and full_url.startswith("urn:")
            and str(e["request"]["method"]).upper() in ("POST", "PUT")
        ):
            mapping[full_url] = ""
    results: dict[int, dict[str, Any]] = {}
    svc.store.defer_integrity = True
    try:
        with svc.ctx.session.begin_nested():
            pending = list(order)
            progress = True
            while pending and progress:
                progress = False
                for i, e in list(pending):
                    res = e.get("resource")
                    refs = [c[k] for c, k in walk_references(res)] if isinstance(res, dict) else []
                    if any(mapping.get(r) == "" for r in refs):
                        continue  # depends on an entry that has not been created yet
                    _resolve_references([e], svc, mapping)
                    try:
                        out = _execute(svc, e)
                    except FhirError as err:
                        err.diagnostics = f"Bundle.entry[{i}]: {err.diagnostics}"
                        raise
                    results[i] = out
                    full_url = e.get("fullUrl")
                    if isinstance(full_url, str) and full_url in mapping:
                        sr = split_reference(out["response"].get("location", ""))
                        if sr:
                            mapping[full_url] = f"{sr[0]}/{sr[1]}"
                    pending.remove((i, e))
                    progress = True
            if pending:
                raise invalid("Circular or unresolvable urn:uuid references between entries")
            svc.store.flush_integrity()
    finally:
        svc.store.defer_integrity = False
    return {
        "resourceType": "Bundle",
        "type": "transaction-response",
        "entry": [results[i] for i in range(len(entries))],
    }


def outcome_ok(msg: str) -> dict[str, Any]:
    return operation_outcome(msg)


__all__ = ["json", "process_bundle"]
