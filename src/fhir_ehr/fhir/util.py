"""Small helpers shared across the FHIR layer."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

ID_RE = re.compile(r"^[A-Za-z0-9\-.]{1,64}$")


def utcnow() -> datetime:
    """Naive UTC timestamp (all datetimes in the store are naive UTC)."""
    return datetime.now(UTC).replace(tzinfo=None)


def fhir_instant(dt: datetime) -> str:
    return (
        dt.replace(tzinfo=None).strftime("%Y-%m-%dT%H:%M:%S.")
        + f"{dt.microsecond // 1000:03d}+00:00"
    )


def fold(text: str) -> str:
    """Case- and accent-insensitive form used for string search."""
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c)).casefold().strip()


def split_reference(ref: str) -> tuple[str, str] | None:
    """``Patient/1`` or ``http://x/fhir/Patient/1[/_history/2]`` -> ``("Patient", "1")``."""
    parts = ref.split("?", maxsplit=1)[0].strip("/").split("/")
    if "_history" in parts:
        parts = parts[: parts.index("_history")]
    if len(parts) >= 2 and ID_RE.match(parts[-1]) and parts[-2][:1].isupper():
        return parts[-2], parts[-1]
    return None


def walk_references(node: Any) -> Iterator[tuple[dict[str, Any], str]]:
    """Yield ``(container, key)`` for every ``reference`` string in a JSON tree."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "reference" and isinstance(value, str):
                yield node, key
            else:
                yield from walk_references(value)
    elif isinstance(node, list):
        for item in node:
            yield from walk_references(item)


def parse_instant(value: str) -> datetime:
    """Parse a FHIR dateTime/instant string to naive UTC (date-only => midnight)."""
    v = value.strip()
    if len(v) == 4:
        v += "-01-01"
    elif len(v) == 7:
        v += "-01"
    dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt
