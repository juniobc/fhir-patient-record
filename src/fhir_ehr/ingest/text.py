"""Text out of documents: PDF text layers, Word/OpenDocument, RTF, HTML, e-mail, plain text."""

from __future__ import annotations

import email
import email.policy
import html
import io
import re
import zipfile
from html.parser import HTMLParser

MAX_CHARS = 60_000


class ExtractionError(ValueError):
    pass


class NoTextLayer(ExtractionError):
    """A scanned PDF: pages are images, so the text has to be read by a vision model."""


def pdf_page_images(data: bytes, max_pages: int = 10) -> list[tuple[bytes, str]]:
    """The images embedded in the first pages of a PDF (a scan has one per page)."""
    from pypdf import PdfReader

    from fhir_ehr.ingest.detect import image_mime

    out: list[tuple[bytes, str]] = []
    for page in PdfReader(io.BytesIO(data)).pages[:max_pages]:
        for img in page.images:
            raw = img.data
            mime = image_mime(raw)
            if mime is None:
                try:  # JBIG2, CCITT and friends: let Pillow (bundled by pypdf) re-encode
                    buf = io.BytesIO()
                    img.image.save(buf, format="PNG")  # type: ignore[union-attr]
                    raw, mime = buf.getvalue(), "image/png"
                except Exception:  # noqa: S112 - an unreadable image is skipped
                    continue
            out.append((raw, mime))
    return out


def _xml_paragraphs(xml: str, para: str, cell: str, row: str) -> str:
    # a cell's last paragraph ends the cell (tab), a row ends the line
    xml = re.sub(rf"</{para}>\s*</{cell}>", "\t", xml)
    xml = re.sub(rf"\t?\s*</{row}>", "\n", xml)
    xml = re.sub(rf"</{para}>", "\n", xml)
    xml = re.sub(r"<[^>]+>", "", xml)
    return html.unescape(re.sub(r"[ \t]+\n", "\n", xml)).strip()


def from_docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read("word/document.xml").decode("utf-8", errors="replace")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ExtractionError("The Word document could not be read") from exc
    xml = re.sub(r"<w:tab/>", "\t", xml)
    xml = re.sub(r"<w:br/>", "\n", xml)
    return _xml_paragraphs(xml, "w:p", "w:tc", "w:tr")


def from_odt(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read("content.xml").decode("utf-8", errors="replace")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ExtractionError("The OpenDocument file could not be read") from exc
    xml = re.sub(r"</text:h>", "\n", xml)
    xml = re.sub(r"<text:tab/>", "\t", xml)
    return _xml_paragraphs(xml, "text:p", "table:table-cell", "table:table-row")


_RTF_SKIP = re.compile(r"\{\\\*[^{}]*(?:\{[^{}]*\}[^{}]*)*\}")
_RTF_TOKEN = re.compile(r"\\'([0-9a-fA-F]{2})|\\u(-?\d+)\??|\\([a-z]+)(-?\d+)? ?|\\([{}\\])|([{}])")
_RTF_DESTINATIONS = ("fonttbl", "colortbl", "stylesheet", "info", "pict", "header", "footer")


def from_rtf(data: bytes) -> str:
    """Plain text of an RTF document (good enough for clinical letters and reports)."""
    raw = data.decode("latin-1")
    raw = _RTF_SKIP.sub("", raw)
    for dest in _RTF_DESTINATIONS:  # drop whole destination groups that carry no body text
        while (i := raw.find("{\\" + dest)) >= 0:
            depth, j = 0, i
            while j < len(raw):
                depth += {"{": 1, "}": -1}.get(raw[j], 0)
                j += 1
                if depth == 0:
                    break
            raw = raw[:i] + raw[j:]

    def sub(m: re.Match[str]) -> str:
        hexa, uni, word, _arg, esc, _brace = m.groups()
        if hexa:
            return bytes([int(hexa, 16)]).decode("cp1252", errors="replace")
        if uni:
            n = int(uni)
            return chr(n + 65536 if n < 0 else n)
        if word in ("par", "line", "row"):
            return "\n"
        if word in ("tab", "cell"):
            return "\t"
        if esc:
            return esc
        return ""

    text = _RTF_TOKEN.sub(sub, raw)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


class _HtmlText(HTMLParser):
    _BLOCK = frozenset({"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "head"):
            self._skip += 1
        elif tag in self._BLOCK:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append("\t")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "head") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def from_html(data: bytes | str) -> str:
    p = _HtmlText()
    p.feed(data if isinstance(data, str) else from_bytes(data))
    text = re.sub(r"[ \t]*\n[ \t\n]*", "\n", "".join(p.parts))
    return re.sub(r"[ \t]{2,}", " ", text).strip()


def from_email(data: bytes) -> tuple[str, list[tuple[str, str, bytes]]]:
    """Subject + readable body of an e-mail, and its attachments (name, type, bytes)."""
    msg = email.message_from_bytes(data, policy=email.policy.default)
    lines = [f"Subject: {msg.get('subject', '')}", f"Date: {msg.get('date', '')}", ""]
    attachments: list[tuple[str, str, bytes]] = []
    body_html = ""
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes):
            continue
        if part.get_filename() or part.get_content_disposition() == "attachment":
            attachments.append((part.get_filename() or "attachment", ctype, payload))
        elif ctype == "text/plain":
            lines.append(from_bytes(payload, part.get_content_charset()))
        elif ctype == "text/html":
            body_html += from_bytes(payload, part.get_content_charset())
    if len(lines) == 3 and body_html:
        lines.append(from_html(body_html))
    return "\n".join(lines).strip(), attachments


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
        raise NoTextLayer(
            "The PDF has no text layer (a scan). Configure a model that reads images "
            "(FHIR_LLM_MODEL or FHIR_LLM_VISION_MODEL) to read it."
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
