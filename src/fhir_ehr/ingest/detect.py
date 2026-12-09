"""Format sniffing from content first, then file name / content type."""

from __future__ import annotations

from typing import Literal

Kind = Literal["fhir-json", "fhir-xml", "cda", "hl7v2", "pdf", "image", "text"]

_IMAGES = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"II*\x00", b"MM\x00*")


def detect(data: bytes, filename: str | None = None, content_type: str | None = None) -> Kind:
    head = data[:2048].lstrip(b"\xef\xbb\xbf \t\r\n")
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(_IMAGES):
        return "image"
    if head.startswith(b"MSH|"):
        return "hl7v2"
    if head.startswith(b"<"):
        text = head.decode("utf-8", errors="ignore")
        if "ClinicalDocument" in text and "urn:hl7-org:v3" in data[:4096].decode(
            "utf-8", errors="ignore"
        ):
            return "cda"
        if 'xmlns="http://hl7.org/fhir"' in data[:4096].decode("utf-8", errors="ignore"):
            return "fhir-xml"
    if head.startswith((b"{", b"[")) and b'"resourceType"' in data[:65536]:
        return "fhir-json"
    name = (filename or "").lower()
    ctype = (content_type or "").lower()
    if name.endswith(".pdf") or "pdf" in ctype:
        return "pdf"
    if ctype.startswith("image/"):
        return "image"
    return "text"
