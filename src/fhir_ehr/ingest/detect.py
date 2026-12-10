"""Format sniffing from content first, then file name / content type."""

from __future__ import annotations

import io
import re
import zipfile
from typing import Literal

Kind = Literal[
    "fhir-json",
    "fhir-xml",
    "cda",
    "hl7v2",
    "pdf",
    "image",
    "docx",
    "odt",
    "rtf",
    "html",
    "email",
    "text",
]

_IMAGES = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"II*\x00", b"MM\x00*")
_EMAIL_HEADER = re.compile(
    rb"^(?:Return-Path|Received|From|To|Subject|Date|MIME-Version|Message-ID|Content-Type):",
    re.I | re.M,
)
_EXTENSIONS: dict[str, Kind] = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".odt": "odt",
    ".rtf": "rtf",
    ".html": "html",
    ".htm": "html",
    ".eml": "email",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".gif": "image",
    ".tif": "image",
    ".tiff": "image",
}


def image_mime(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"GIF8"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith((b"II*\x00", b"MM\x00*")):
        return "image/tiff"
    return None


def _zip_kind(data: bytes) -> Kind | None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = set(z.namelist())
            if "word/document.xml" in names:
                return "docx"
            if {"content.xml", "mimetype"} <= names and b"opendocument.text" in z.read("mimetype"):
                return "odt"
    except zipfile.BadZipFile:
        return None
    return None


def detect(data: bytes, filename: str | None = None, content_type: str | None = None) -> Kind:
    head = data[:2048].lstrip(b"\xef\xbb\xbf \t\r\n")
    if head.startswith(b"%PDF"):
        return "pdf"
    if image_mime(head):
        return "image"
    if head.startswith(b"PK\x03\x04"):
        z = _zip_kind(data)
        if z:
            return z
    if head.startswith(b"{\\rtf"):
        return "rtf"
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
        low = text.lower()
        if low.startswith("<!doctype html") or "<html" in low[:512] or "<body" in low:
            return "html"
    if head.startswith((b"{", b"[")) and b'"resourceType"' in data[:65536]:
        return "fhir-json"
    if len(_EMAIL_HEADER.findall(head)) >= 2 and _EMAIL_HEADER.match(head):
        return "email"
    name = (filename or "").lower()
    for ext, kind in _EXTENSIONS.items():
        if name.endswith(ext):
            return kind
    ctype = (content_type or "").lower()
    if "pdf" in ctype:
        return "pdf"
    if ctype.startswith("image/"):
        return "image"
    if "html" in ctype:
        return "html"
    if "rfc822" in ctype:
        return "email"
    return "text"
