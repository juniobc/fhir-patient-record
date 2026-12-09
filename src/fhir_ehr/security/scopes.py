"""SMART on FHIR scope parsing (v1 ``.read/.write/.*`` and v2 ``.cruds`` syntax)."""

from __future__ import annotations

import re
from dataclasses import dataclass

_SCOPE_RE = re.compile(
    r"^(?P<ctx>patient|user|system)/(?P<type>\*|[A-Z][A-Za-z]+)\.(?P<perm>\*|read|write|[cruds]+)"
    r"(?:\?.*)?$"
)

ACTION_LETTER = {
    "read": "r",
    "vread": "r",
    "history": "r",
    "search": "s",
    "create": "c",
    "update": "u",
    "delete": "d",
}


@dataclass(frozen=True)
class Scope:
    context: str  # patient | user | system
    rtype: str  # "*" or a resource type
    perms: frozenset[str]  # subset of {"c","r","u","d","s"}

    def allows(self, action: str, rtype: str) -> bool:
        return (self.rtype in ("*", rtype)) and ACTION_LETTER[action] in self.perms


def parse_scopes(scope_string: str) -> list[Scope]:
    """Parse a space-separated scope string; non-resource scopes (openid, ...) are ignored."""
    scopes: list[Scope] = []
    for token in scope_string.split():
        m = _SCOPE_RE.match(token)
        if not m:
            continue
        perm = m["perm"]
        if perm == "*":
            letters = frozenset("cruds")
        elif perm == "read":
            letters = frozenset("rs")
        elif perm == "write":
            letters = frozenset("cud")
        else:
            letters = frozenset(perm)
            if not letters <= frozenset("cruds"):
                continue
        scopes.append(Scope(m["ctx"], m["type"], letters))
    return scopes


def is_resource_scope(token: str) -> bool:
    return bool(_SCOPE_RE.match(token))
