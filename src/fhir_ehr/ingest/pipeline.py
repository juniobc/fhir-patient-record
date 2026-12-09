"""Entry point: bytes in (any supported source), draft transaction Bundle out."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fhir_ehr.fhir import validation
from fhir_ehr.ingest import cda, extract, fhir_native, text
from fhir_ehr.ingest.detect import Kind, detect
from fhir_ehr.ingest.draft import TAG_SYSTEM, Draft
from fhir_ehr.mapping import hl7v2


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


def ingest(
    data: bytes,
    *,
    filename: str | None = None,
    content_type: str | None = None,
    llm: Callable[[str], str] | None = None,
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
        elif kind == "image":
            raise IngestError(
                "Images need OCR, which is not part of this build. "
                "Submit a text-based PDF or the text."
            )
        else:
            if llm is None:
                raise IngestError(
                    "Free-text and PDF documents need a language model (set FHIR_LLM_MODEL).", 501
                )
            body = text.from_pdf(data) if kind == "pdf" else text.from_bytes(data)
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
                content_type="application/pdf" if kind == "pdf" else "text/plain",
                language=language,
            )
            bundle, machine = draft.bundle(), True
    except (cda.CdaError, fhir_native.NativeError, hl7v2.Hl7Error, text.ExtractionError) as exc:
        raise IngestError(str(exc)) from exc
    if not bundle.get("entry"):
        raise IngestError("Nothing could be extracted from the document")
    _validate(bundle, warnings)
    return IngestResult(bundle, kind, language, warnings, machine)


__all__ = ["TAG_SYSTEM", "IngestError", "IngestResult", "ingest"]
