"""Text out of documents: text layer of PDFs, or plain text in any encoding."""

from __future__ import annotations

import io

MAX_CHARS = 60_000


class ExtractionError(ValueError):
    pass


def from_pdf(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ExtractionError("The PDF is encrypted")
        pages = [p.extract_text() or "" for p in reader.pages]
    except PyPdfError as exc:
        raise ExtractionError(f"The PDF could not be read: {exc}") from exc
    text = "\n\n".join(pages).strip()
    if len(text) < 20:
        raise ExtractionError(
            "The PDF has no text layer (scanned image). OCR is not part of this build; run OCR "
            "first and submit the text, or submit a text-based PDF."
        )
    return text


def from_bytes(data: bytes, charset: str | None = None) -> str:
    """Decode text: declared charset first, then BOMs, UTF-8, and a Windows-1252 fallback."""
    if charset:
        try:
            return data.decode(charset)
        except (LookupError, UnicodeDecodeError):
            pass
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")
