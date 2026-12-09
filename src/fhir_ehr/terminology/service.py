"""Lookup / validate / expand over the curated terminology."""

from __future__ import annotations

from typing import Any

from fhir_ehr.terminology import data


def lookup(system: str, code: str) -> str | None:
    return data.CODE_SYSTEMS.get(system, {}).get(code)


def known_system(system: str) -> bool:
    return system in data.CODE_SYSTEMS


def value_set_members(vs_id: str) -> list[tuple[str, str, str]]:
    vs = data.VALUE_SETS.get(vs_id)
    if vs is None:
        raise KeyError(vs_id)
    only: dict[str, list[str]] = vs.get("only", {})  # type: ignore[assignment]
    members: list[tuple[str, str, str]] = []
    for system in vs["include"]:  # type: ignore[attr-defined]
        codes = only.get(system) or list(data.CODE_SYSTEMS[system])
        members.extend((system, c, data.CODE_SYSTEMS[system][c]) for c in codes)
    return members


def vs_id_from_url(url: str) -> str | None:
    vs_id = url.rsplit("/", 1)[-1]
    return vs_id if vs_id in data.VALUE_SETS else None


def expand(vs_id: str, filter_text: str | None = None) -> dict[str, Any]:
    members = value_set_members(vs_id)
    if filter_text:
        f = filter_text.casefold()
        members = [m for m in members if f in m[2].casefold() or f in m[1].casefold()]
    return {
        "resourceType": "ValueSet",
        "id": vs_id,
        "url": data.URL_PREFIX + vs_id,
        "status": "active",
        "title": data.VALUE_SETS[vs_id]["title"],
        "expansion": {
            "total": len(members),
            "contains": [{"system": s, "code": c, "display": d} for s, c, d in members],
        },
    }


def validate_code(vs_id: str, system: str | None, code: str) -> tuple[bool, str | None]:
    for s, c, d in value_set_members(vs_id):
        if c == code and (system is None or s == system):
            return True, d
    return False, None


def value_set_resource(vs_id: str) -> dict[str, Any]:
    return {
        "resourceType": "ValueSet",
        "id": vs_id,
        "url": data.URL_PREFIX + vs_id,
        "status": "active",
        "title": data.VALUE_SETS[vs_id]["title"],
        "compose": {"include": [{"system": s} for s in data.VALUE_SETS[vs_id]["include"]]},  # type: ignore[attr-defined]
    }
