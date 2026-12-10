"""Entry point: bytes in (any supported source), draft transaction Bundle out.

Structured sources (FHIR JSON/XML, CDA, HL7 v2) are mapped by code, with no model. Everything else
is turned into text first (PDF, Word, OpenDocument, RTF, HTML, e-mail with its attachments; scans
and photos through a vision model) and the text goes through the language-model extraction in
:mod:`fhir_ehr.ingest.extract`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fhir_ehr.fhir import validation
from fhir_ehr.ingest import cda, extract, fhir_native, text
from fhir_ehr.ingest.detect import Kind, detect, image_mime
from fhir_ehr.ingest.draft import TAG_SYSTEM, Draft
from fhir_ehr.mapping import hl7v2

Vision = Callable[[str, bytes, str], str]

TRANSCRIBE = (
    "This image is (part of) a medical document. Transcribe ALL of its text exactly as written, "
    "in the original language, keeping one table row per line. Do not translate, summarise or "
    "add anything. Return only the transcription."
)

MIME = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "odt": "application/vnd.oasis.opendocument.text",
    "rtf": "application/rtf",
    "html": "text/html",
    "email": "message/rfc822",
    "text": "text/plain",
}

MAX_IMAGES = 10


class IngestError(ValueError):
    """The document cannot be processed (message is safe to show to the caller)."""

    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class IngestResult:
    bundle: dict[str, Any]
    kind: Kind
    language: str | None = None
    warnings: list[str] = field(default_factory=list)
    machine_extracted: bool = False


def _validate(bundle: dict[str, Any], warnings: list[str]) -> None:
    for e in bundle.get("entry", []):
        res = e["resource"]
        for issue in validation.validate(dict(res)):
            if issue["severity"] == "error":
                warnings.append(f"{res['resourceType']}: {issue['diagnostics']}"[:300])


def _read_images(images: list[tuple[bytes, str]], vision: Vision | None) -> str:
    if vision is None:
        raise IngestError(
            "Scans and photos need a model that reads images "
            "(set FHIR_LLM_MODEL or FHIR_LLM_VISION_MODEL).",
            501,
        )
    return "\n\n".join(vision(TRANSCRIBE, img, mime).strip() for img, mime in images[:MAX_IMAGES])


def _to_text(
    data: bytes,
    kind: Kind,
    vision: Vision | None,
    warnings: list[str],
    *,
    depth: int = 0,
) -> str:
    if kind == "pdf":
        try:
            return text.from_pdf(data)
        except text.NoTextLayer:
            images = text.pdf_page_images(data)
            if not images:
                raise
            return _read_images(images, vision)
    if kind == "image":
        mime = image_mime(data) or "image/png"
        return _read_images([(data, mime)], vision)
    if kind == "docx":
        return text.from_docx(data)
    if kind == "odt":
        return text.from_odt(data)
    if kind == "rtf":
        return text.from_rtf(data)
    if kind == "html":
        return text.from_html(data)
    if kind == "email":
        body, attachments = text.from_email(data)
        parts = [body]
        for name, ctype, payload in attachments:
            sub = detect(payload, name, ctype)
            if depth or sub in ("fhir-json", "fhir-xml", "cda", "hl7v2", "email"):
                warnings.append(f"Attachment {name} ({sub}) not read here; convert it on its own")
                continue
            try:
                parts.append(
                    f"--- Attachment: {name} ---\n"
                    + _to_text(payload, sub, vision, warnings, depth=1)
                )
            except (text.ExtractionError, IngestError) as exc:
                warnings.append(f"Attachment {name} skipped: {exc}"[:300])
        return "\n\n".join(parts)
    return text.from_bytes(data)


def ingest(
    data: bytes,
    *,
    filename: str | None = None,
    content_type: str | None = None,
    llm: Callable[[str], str] | None = None,
    vision: Vision | None = None,
) -> IngestResult:
    kind = detect(data, filename, content_type)
    warnings: list[str] = []
    language: str | None = None
    machine = False
    try:
        if kind in ("fhir-json", "fhir-xml"):
            doc = (
                fhir_native.parse_json(data) if kind == "fhir-json" else fhir_native.parse_xml(data)
            )
            bundle, warnings = fhir_native.to_transaction(doc)
        elif kind == "cda":
            draft = Draft("cda")
            warnings = cda.convert(data, draft)
            draft.source_document(
                data, filename=filename, content_type="application/xml", language=None
            )
            bundle, machine = draft.bundle(), True
        elif kind == "hl7v2":
            conv = hl7v2.convert(data.decode("utf-8", errors="replace"))
            bundle, warnings = conv.bundle, list(conv.warnings)
        else:
            if llm is None:
                raise IngestError(
                    "This kind of document needs a language model (set FHIR_LLM_MODEL).", 501
                )
            body = _to_text(data, kind, vision, warnings)
            if len(body.strip()) < 3:
                raise IngestError("No readable text was found in the document")
            if len(body) > text.MAX_CHARS:
                warnings.append(f"Document truncated to {text.MAX_CHARS} characters")
                body = body[: text.MAX_CHARS]
            draft = Draft("machine-extracted")
            try:
                language = extract.run(body, llm, draft, warnings)
            except ValueError as exc:
                raise IngestError(str(exc)) from exc
            draft.source_document(
                data,
                filename=filename,
                content_type=image_mime(data) or MIME.get(kind, "application/octet-stream"),
                language=language,
            )
            bundle, machine = draft.bundle(), True
    except (cda.CdaError, fhir_native.NativeError, hl7v2.Hl7Error, text.ExtractionError) as exc:
        raise IngestError(str(exc)) from exc
    if not bundle.get("entry"):
        raise IngestError("Nothing could be extracted from the document")
    _validate(bundle, warnings)
    return IngestResult(bundle, kind, language, warnings, machine)


__all__ = ["TAG_SYSTEM", "IngestError", "IngestResult", "Vision", "ingest"]
