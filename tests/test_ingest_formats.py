"""Every document kind the converter reads: office files, RTF, HTML, e-mail, photos, CLI, MCP."""

from __future__ import annotations

import io
import json
import zipfile
from email.message import EmailMessage
from typing import Any

import pytest

from fhir_ehr.ingest import IngestError, ingest
from fhir_ehr.ingest import text as tx
from fhir_ehr.ingest.detect import detect

REPLY = {
    "language": "pt-BR",
    "patient": {"family": "Prado", "given": ["Joana"], "gender": "female"},
    "conditions": [{"text": "Hipertensão arterial", "system": "SNOMED", "code": "38341003"}],
}


def model(seen: list[str]):
    def complete(prompt: str) -> str:
        seen.append(prompt)
        return json.dumps(REPLY, ensure_ascii=False)

    return complete


def docx(paragraphs: list[str]) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}<w:tbl><w:tr><w:tc><w:p><w:r><w:t>PA</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>150/95</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


def odt(paragraphs: list[str]) -> bytes:
    body = "".join(f"<text:p>{p}</text:p>" for p in paragraphs)
    xml = (
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><office:body><office:text>'
        f"<text:h>Laudo</text:h>{body}</office:text></office:body></office:document-content>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        z.writestr("content.xml", xml)
    return buf.getvalue()


RTF = (
    rb"{\rtf1\ansi\deff0{\fonttbl{\f0 Arial;}}{\colortbl;\red0\green0\blue0;}"
    rb"{\*\generator Writer;}\f0 Paciente: Joana Prado\par Diagn\'f3stico: hipertens\'e3o"
    rb"\par Press\u227?o 150/95\tab mmHg}"
)

HTML = (
    b"<!DOCTYPE html><html><head><title>x</title><style>p{color:red}</style>"
    b"<script>alert(1)</script></head><body><h1>Alta hospitalar</h1>"
    b"<p>Paciente: Joana Prado</p><table><tr><td>PA</td><td>150/95</td></tr></table></body></html>"
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def test_detects_every_kind():
    assert detect(docx(["a"])) == "docx"
    assert detect(odt(["a"])) == "odt"
    assert detect(RTF) == "rtf"
    assert detect(HTML) == "html"
    assert detect(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image"
    assert detect(b"From: a@b.c\nSubject: x\nMIME-Version: 1.0\n\nhi") == "email"
    assert detect(b"PK\x03\x04garbage", "x.docx") == "docx"
    assert detect(b"plain", "scan.JPG") == "image"
    assert detect(b"plain", None, "message/rfc822") == "email"
    assert detect(b"plain") == "text"


def test_office_rtf_and_html_text():
    t = tx.from_docx(docx(["Paciente: Joana Prado", "Hipertensão &amp; diabetes"]))
    assert "Joana Prado\n" in t and "Hipertensão & diabetes" in t and "PA\t" in t
    assert "Laudo" in tx.from_odt(odt(["Paciente: Joana"]))
    r = tx.from_rtf(RTF)
    assert "Diagnóstico: hipertensão" in r and "Pressão 150/95\tmmHg" in r
    assert "Arial" not in r and "Writer" not in r
    h = tx.from_html(HTML)
    assert "Alta hospitalar" in h and "PA\t150/95" in h.replace(" ", "")
    assert "alert" not in h and "color" not in h
    with pytest.raises(tx.ExtractionError):
        tx.from_docx(b"not a zip")


@pytest.mark.parametrize(
    ("data", "name", "needle", "mime"),
    [
        (docx(["Paciente: Joana Prado"]), "carta.docx", "Joana Prado", "wordprocessingml"),
        (odt(["Paciente: Joana Prado"]), "laudo.odt", "Joana Prado", "opendocument"),
        (RTF, "nota.rtf", "Joana Prado", "rtf"),
        (HTML, "alta.html", "Joana Prado", "html"),
    ],
)
def test_office_documents_become_fhir(data, name, needle, mime):
    seen: list[str] = []
    r = ingest(data, filename=name, llm=model(seen))
    assert needle in seen[0] and r.machine_extracted and r.language == "pt-BR"
    kinds = [e["resource"]["resourceType"] for e in r.bundle["entry"]]
    assert kinds == ["Patient", "Condition", "DocumentReference"]
    att = r.bundle["entry"][-1]["resource"]["content"][0]["attachment"]
    assert mime in att["contentType"] and att["title"] == name
    assert r.warnings == []  # the draft passes the server's own validation
    cond = r.bundle["entry"][1]["resource"]
    assert cond["clinicalStatus"]["coding"][0]["code"] == "active"
    assert cond["verificationStatus"]["coding"][0]["code"] == "unconfirmed"


def test_photo_and_email_with_attachments_use_vision_for_images():
    looked: list[tuple[str, int]] = []

    def vision(prompt: str, image: bytes, mime: str) -> str:
        looked.append((mime, len(image)))
        assert "Transcribe" in prompt
        return "Receita: losartana 50 mg"

    seen: list[str] = []
    r = ingest(PNG, filename="foto.png", llm=model(seen), vision=vision)
    assert looked == [("image/png", len(PNG))] and "losartana" in seen[0]
    assert r.bundle["entry"][-1]["resource"]["content"][0]["attachment"]["contentType"] == (
        "image/png"
    )

    msg = EmailMessage()
    msg["From"] = "lab@example.org"
    msg["To"] = "clinic@example.org"
    msg["Subject"] = "Resultado de exame"
    msg.set_content("Segue o laudo de Joana Prado.")
    msg.add_attachment(
        docx(["Hemoglobina 13,2 g/dL"]),
        maintype="application",
        subtype="vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename="laudo.docx",
    )
    msg.add_attachment(PNG, maintype="image", subtype="png", filename="receita.png")
    msg.add_attachment(b"MSH|^~\\&|A", maintype="text", subtype="plain", filename="adt.hl7")
    seen.clear()
    r = ingest(bytes(msg), llm=model(seen), vision=vision)
    assert r.kind == "email"
    prompt = seen[0]
    assert "Resultado de exame" in prompt and "Joana Prado" in prompt
    assert "Hemoglobina 13,2" in prompt and "losartana" in prompt
    assert any("adt.hl7" in w for w in r.warnings)  # structured attachments are not guessed


def test_email_html_only_body_and_no_text():
    msg = EmailMessage()
    msg["From"] = "a@b.c"
    msg["Subject"] = "Alta"
    msg.set_content("<p>Paciente <b>Joana</b></p>", subtype="html")
    body, attachments = tx.from_email(bytes(msg))
    assert "Paciente Joana" in body and attachments == []
    with pytest.raises(IngestError, match="No readable text"):
        ingest(b"   \n ", filename="x.txt", llm=model([]))


def test_cli_convert(tmp_path, capsys, monkeypatch):
    from fhir_ehr.cli import main

    monkeypatch.delenv("FHIR_LLM_MODEL", raising=False)
    msg = "MSH|^~\\&|A|B|C|D|202401011200||ADT^A01|1|P|2.5\rPID|1||123^^^H^MR||Doe^Jane||19800101|F"
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "adt.hl7").write_text(msg)
    (tmp_path / "in" / "nota.txt").write_text("texto livre")
    assert main(["convert", str(tmp_path / "in" / "adt.hl7")]) == 0
    out = capsys.readouterr()
    assert json.loads(out.out)["type"] == "transaction"
    assert "structured formats only" in out.err and "hl7v2 -> " in out.err
    # several files need an output directory; free text without a model fails but others go on
    assert main(["convert", str(tmp_path / "in")]) == 2
    assert main(["convert", "-q", str(tmp_path / "in"), "-o", str(tmp_path / "out")]) == 1
    assert (tmp_path / "out" / "adt.fhir.json").exists()
    assert not (tmp_path / "out" / "nota.fhir.json").exists()


def test_cli_refuses_hosted_model_unless_allowed(monkeypatch):
    from fhir_ehr.convert import models

    monkeypatch.setenv("FHIR_LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("FHIR_LLM_MODEL", "some-model")
    monkeypatch.setenv("FHIR_LLM_API_KEY", "k")
    monkeypatch.delenv("EHR_INGEST_ALLOW_REMOTE_LLM", raising=False)
    llm, vision, note = models(False)
    assert llm is None and vision is None and "not allowed" in note
    llm, vision, note = models(True)
    assert llm is not None and vision is not None
    monkeypatch.setenv("FHIR_LLM_PROVIDER", "openai-compatible")
    llm, vision, note = models(False)
    assert llm is not None and note == "local model"


def test_vision_providers_send_images(monkeypatch):
    import httpx

    from fhir_ehr.deid import providers

    sent: list[dict[str, Any]] = []

    def fake_post(self, url, headers=None, json=None):
        sent.append({"url": str(url), "json": json})
        if "anthropic" in str(url):
            body: dict[str, Any] = {"content": [{"type": "text", "text": "A"}]}
        elif "generateContent" in str(url):
            body = {"candidates": [{"content": {"parts": [{"text": "G"}]}}]}
        else:
            body = {"choices": [{"message": {"content": "O"}}]}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.Client, "post", fake_post)
    env = {"FHIR_LLM_MODEL": "m", "FHIR_LLM_API_KEY": "k"}
    assert (
        providers.vision_from_env({**env, "FHIR_LLM_PROVIDER": "anthropic"})("p", PNG, "image/png")
        == "A"
    )
    assert (
        providers.vision_from_env({**env, "FHIR_LLM_PROVIDER": "gemini"})("p", PNG, "image/png")
        == "G"
    )
    assert (
        providers.vision_from_env({"FHIR_LLM_MODEL": "m", "FHIR_LLM_VISION_MODEL": "v"})(
            "p", PNG, "image/png"
        )
        == "O"
    )
    assert sent[0]["json"]["messages"][0]["content"][0]["type"] == "image"
    assert "inline_data" in sent[1]["json"]["contents"][0]["parts"][0]
    assert sent[2]["json"]["model"] == "v"
    assert sent[2]["json"]["messages"][0]["content"][1]["image_url"]["url"].startswith(
        "data:image/png;base64,"
    )
    with pytest.raises(providers.LLMNotConfigured):
        providers.vision_from_env({})
    with pytest.raises(providers.LLMNotConfigured):
        providers.vision_from_env({"FHIR_LLM_MODEL": "m", "FHIR_LLM_PROVIDER": "gemini"})


def test_standalone_converter_mcp_tools(tmp_path):
    pytest.importorskip("mcp")
    import asyncio
    import base64

    from fhir_ehr.mcp_server import build_converter

    server = build_converter()
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert names == {"convert_document", "check_brazilian_id", "to_rnds_patient"}

    def call(name: str, args: dict[str, Any]) -> Any:
        res = asyncio.run(server.call_tool(name, args))
        content = res[0] if isinstance(res, tuple) else res
        return json.loads(content[0].text)

    msg = "MSH|^~\\&|A|B|C|D|202401011200||ADT^A01|1|P|2.5\rPID|1||123^^^H^MR||Doe^Jane||19800101|F"
    f = tmp_path / "adt.hl7"
    f.write_text(msg)
    out = call("convert_document", {"path": str(f)})
    assert out["source"] == "hl7v2" and out["resources"]["Patient"] == 1
    out = call("convert_document", {"content_base64": base64.b64encode(msg.encode()).decode()})
    assert out["bundle"]["type"] == "transaction"
    assert call("check_brazilian_id", {"value": "529.982.247-25"}) == {
        "type": "CPF",
        "valid": True,
        "system": "http://rnds.saude.gov.br/fhir/r4/NamingSystem/cpf",
    }
    assert call("check_brazilian_id", {"value": "123"})["valid"] is False
    p = call("to_rnds_patient", {"patient": {"resourceType": "Patient"}, "cpf": "52998224725"})
    assert p["identifier"][0]["value"] == "52998224725"
