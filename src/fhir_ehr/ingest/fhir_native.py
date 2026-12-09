"""Documents that are already FHIR (JSON or XML, any country's profile): normalise to a draft.

Codes and profiles of the source country are kept as they are; only the container is
normalised (transaction Bundle, ``urn:uuid`` ids, rewritten references).
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException
from fhir.resources.R4B import get_fhir_model_class

from fhir_ehr.ingest.draft import TAG_SYSTEM


class NativeError(ValueError):
    pass


def parse_json(data: bytes) -> dict[str, Any]:
    try:
        doc = json.loads(data.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise NativeError(f"Not valid JSON: {exc}") from exc
    if not isinstance(doc, dict) or "resourceType" not in doc:
        raise NativeError("JSON is not a FHIR resource")
    return doc


def parse_xml(data: bytes) -> dict[str, Any]:
    try:
        SafeET.fromstring(data)  # rejects DTDs, entities and other XML attack surface
    except DefusedXmlException as exc:
        raise NativeError(f"XML rejected for safety: {exc}") from exc
    except SafeET.ParseError as exc:
        raise NativeError(f"Not well-formed XML: {exc}") from exc
    root = SafeET.fromstring(data)
    rtype = root.tag.rsplit("}", 1)[-1]
    try:
        model = get_fhir_model_class(rtype)
        parsed: dict[str, Any] = model.model_validate_xml(data).model_dump(
            mode="json", exclude_none=True
        )
    except Exception as exc:
        raise NativeError(f"FHIR XML could not be read: {exc}") from exc
    return parsed


def _rewrite(node: Any, mapping: dict[str, str]) -> Any:
    if isinstance(node, dict):
        return {
            k: (
                mapping.get(v, v)
                if k == "reference" and isinstance(v, str)
                else _rewrite(v, mapping)
            )
            for k, v in node.items()
        }
    if isinstance(node, list):
        return [_rewrite(x, mapping) for x in node]
    return node


def to_transaction(doc: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """A single resource or any Bundle (document, collection, searchset...) -> transaction."""
    warnings: list[str] = []
    if doc["resourceType"] != "Bundle":
        items: list[tuple[dict[str, Any], dict[str, Any]]] = [({}, doc)]
    else:
        items = [(e, e["resource"]) for e in doc.get("entry", []) if "resource" in e]
        if doc.get("type") == "document":
            warnings.append("Document Bundle flattened: the Composition is imported as a resource")
    mapping: dict[str, str] = {}
    keyed: list[tuple[str, dict[str, Any]]] = []
    for entry, res in items:
        new = f"urn:uuid:{uuid.uuid4()}"
        if entry.get("fullUrl"):
            mapping[entry["fullUrl"]] = new
        if res.get("id"):
            mapping[f"{res['resourceType']}/{res['id']}"] = new
        keyed.append((new, res))
    entries = []
    for full, res in keyed:
        res = _rewrite({k: v for k, v in res.items() if k != "id"}, mapping)
        res.setdefault("meta", {}).setdefault("tag", []).append(
            {"system": TAG_SYSTEM, "code": "fhir-import"}
        )
        entries.append(
            {
                "fullUrl": full,
                "resource": res,
                "request": {"method": "POST", "url": res["resourceType"]},
            }
        )
    return {"resourceType": "Bundle", "type": "transaction", "entry": entries}, warnings
