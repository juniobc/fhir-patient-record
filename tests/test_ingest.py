# ruff: noqa: E501
from __future__ import annotations

import io
import json
from typing import Any

import pytest

from fhir_ehr.ingest import IngestError, ingest
from fhir_ehr.ingest.detect import detect

CDA_PT = """<?xml version="1.0" encoding="UTF-8"?>
<ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
 <recordTarget><patientRole>
  <id root="2.16.840.1.113883.13.237" extension="000111222"/>
  <patient><name><given>Joana</given><family>Prado</family></name>
   <administrativeGenderCode code="F" codeSystem="2.16.840.1.113883.5.1"/>
   <birthTime value="19750310"/></patient></patientRole></recordTarget>
 <component><structuredBody>
  <component><section><code code="11450-4" codeSystem="2.16.840.1.113883.6.1"/>
   <title>Problemas</title>
   <entry><act><entryRelationship><observation>
     <value xsi:type="CD" code="38341003" codeSystem="2.16.840.1.113883.6.96"
            displayName="Hipertensão arterial"/>
     <effectiveTime><low value="20180105"/></effectiveTime></observation></entryRelationship></act></entry>
  </section></component>
  <component><section><code code="10160-0" codeSystem="2.16.840.1.113883.6.1"/>
   <entry><substanceAdministration moodCode="EVN"><consumable><manufacturedProduct>
     <manufacturedMaterial><code code="C09AA05" codeSystem="2.16.840.1.113883.6.73"
        displayName="Ramipril"/></manufacturedMaterial></manufacturedProduct></consumable>
   </substanceAdministration></entry></section></component>
  <component><section><code code="8716-3" codeSystem="2.16.840.1.113883.6.1"/>
   <entry><organizer><component><observation>
     <code code="8867-4" codeSystem="2.16.840.1.113883.6.1" displayName="Frequência cardíaca"/>
     <effectiveTime value="20240301"/>
     <value xsi:type="PQ" value="72" unit="/min"/></observation></component></organizer></entry>
  </section></component>
  <component><section><code code="42349-1" codeSystem="2.16.840.1.113883.6.1"/>
   <title>Motivo da consulta</title></section></component>
 </structuredBody></component>
</ClinicalDocument>"""

FHIR_XML = """<Bundle xmlns="http://hl7.org/fhir"><type value="collection"/>
 <entry><fullUrl value="http://example.de/fhir/Patient/p1"/><resource>
  <Patient><id value="p1"/><name><family value="Müller"/><given value="Hans"/></name>
  <gender value="male"/></Patient></resource></entry>
 <entry><fullUrl value="http://example.de/fhir/Condition/c1"/><resource>
  <Condition><id value="c1"/>
   <clinicalStatus><coding><system value="http://terminology.hl7.org/CodeSystem/condition-clinical"/>
   <code value="active"/></coding></clinicalStatus>
   <code><text value="Diabetes mellitus Typ 2"/></code>
   <subject><reference value="Patient/p1"/></subject></Condition></resource></entry>
</Bundle>"""

JP_TEXT = "患者: 山田 太郎 (1960-02-11, 男性)\n診断: 2型糖尿病\n血圧 130 mmHg (2024-05-01)\n"


def refs(bundle: dict[str, Any]) -> list[str]:
    out: list[str] = []

    def walk(n: Any) -> None:
        if isinstance(n, dict):
            if isinstance(n.get("reference"), str):
                out.append(n["reference"])
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)

    walk(bundle)
    return out


def types(bundle: dict[str, Any]) -> list[str]:
    return [e["resource"]["resourceType"] for e in bundle["entry"]]


def test_detect_formats():
    assert detect(CDA_PT.encode()) == "cda"
    assert detect(FHIR_XML.encode()) == "fhir-xml"
    assert detect(b'{"resourceType": "Patient"}') == "fhir-json"
    assert detect(b"MSH|^~\\&|A|B") == "hl7v2"
    assert detect(b"%PDF-1.7 ...") == "pdf"
    assert detect(b"\x89PNG....") == "image"
    assert detect("全部テキスト".encode()) == "text"


def test_cda_in_portuguese_maps_by_code_not_by_text():
    r = ingest(CDA_PT.encode())
    assert r.kind == "cda"
    t = types(r.bundle)
    assert {
        "Patient",
        "Condition",
        "MedicationStatement",
        "Observation",
        "DocumentReference",
    } <= set(t)
    cond = next(
        e["resource"] for e in r.bundle["entry"] if e["resource"]["resourceType"] == "Condition"
    )
    assert cond["code"]["coding"][0] == {
        "system": "http://snomed.info/sct",
        "code": "38341003",
        "display": "Hipertensão arterial",
    }
    assert cond["onsetDateTime"] == "2018-01-05"
    obs = next(
        e["resource"] for e in r.bundle["entry"] if e["resource"]["resourceType"] == "Observation"
    )
    assert (
        obs["valueQuantity"]["value"] == 72
        and obs["category"][0]["coding"][0]["code"] == "vital-signs"
    )
    pat = r.bundle["entry"][0]
    assert pat["request"]["ifNoneExist"].endswith("|000111222")
    assert any("Motivo da consulta" in w for w in r.warnings)  # unmapped section is reported
    assert all(x.startswith("urn:uuid:") for x in refs(r.bundle))
    assert r.machine_extracted


def test_fhir_xml_from_another_country_becomes_transaction_with_rewritten_refs():
    r = ingest(FHIR_XML.encode())
    assert r.kind == "fhir-xml" and not r.machine_extracted
    assert types(r.bundle) == ["Patient", "Condition"]
    pat_url = r.bundle["entry"][0]["fullUrl"]
    assert r.bundle["entry"][1]["resource"]["subject"]["reference"] == pat_url
    assert all("id" not in e["resource"] for e in r.bundle["entry"])


def test_fhir_json_single_resource_and_garbage():
    r = ingest(json.dumps({"resourceType": "Patient", "gender": "female"}).encode())
    assert types(r.bundle) == ["Patient"]
    with pytest.raises(IngestError):
        ingest(b'{"resourceType": "Patient", broken')
    with pytest.raises(IngestError, match="safety"):
        ingest(
            b'<!DOCTYPE x [<!ENTITY a "b">]><ClinicalDocument xmlns="urn:hl7-org:v3">&a;</ClinicalDocument>'
        )


def test_hl7v2_is_routed_to_existing_converter():
    msg = "MSH|^~\\&|A|B|C|D|202401011200||ADT^A01|1|P|2.5\rPID|1||123^^^H^MR||Doe^Jane||19800101|F"
    r = ingest(msg.encode())
    assert r.kind == "hl7v2" and "Patient" in types(r.bundle)


def fake_model(reply: dict[str, Any], seen: list[str] | None = None):
    def complete(prompt: str) -> str:
        if seen is not None:
            seen.append(prompt)
        return "```json\n" + json.dumps(reply, ensure_ascii=False) + "\n```"

    return complete


JP_REPLY = {
    "language": "ja",
    "patient": {"family": "山田", "given": ["太郎"], "birthDate": "1960-02-11", "gender": "male"},
    "conditions": [
        {"text": "2型糖尿病", "english": "Type 2 diabetes", "system": "SNOMED", "code": "44054006"},
        {"text": "高血圧", "english": "Hypertension", "system": "SNOMED", "code": "9999999999"},
    ],
    "observations": [
        {
            "text": "血圧",
            "english": "Blood pressure",
            "value": 130,
            "unit": "mmHg",
            "date": "2024-05-01",
        },
        {"text": "メモ", "value": "", "date": "2024-05-01"},
    ],
}


def test_free_text_in_japanese_via_model_keeps_original_and_verifies_codes():
    seen: list[str] = []
    r = ingest(JP_TEXT.encode(), filename="note.txt", llm=fake_model(JP_REPLY, seen))
    assert r.language == "ja" and r.machine_extracted
    assert "山田" in seen[0]  # the model gets the original text, whatever the language
    conds = [
        e["resource"] for e in r.bundle["entry"] if e["resource"]["resourceType"] == "Condition"
    ]
    verified, unverified = conds
    assert verified["code"]["coding"][0]["code"] == "44054006"
    assert verified["code"]["text"] == "2型糖尿病"
    assert "coding" not in unverified["code"]  # unknown code is never kept
    assert all(c["verificationStatus"]["coding"][0]["code"] == "unconfirmed" for c in conds)
    assert any("not in the built-in terminology" in w for w in r.warnings)
    assert any("without a value" in w for w in r.warnings)
    doc = next(
        e["resource"]
        for e in r.bundle["entry"]
        if e["resource"]["resourceType"] == "DocumentReference"
    )
    assert doc["content"][0]["attachment"]["language"] == "ja"
    assert doc["subject"]["reference"] == r.bundle["entry"][0]["fullUrl"]


def test_model_errors_and_missing_model():
    with pytest.raises(IngestError, match="language model") as e:
        ingest(JP_TEXT.encode())
    assert e.value.status == 501
    with pytest.raises(IngestError, match="JSON"):
        ingest(b"hello", llm=lambda p: "sorry, I cannot")
    with pytest.raises(IngestError, match="language model"):
        ingest(b"\x89PNG\r\n....")
    with pytest.raises(IngestError, match="reads images"):
        ingest(b"\x89PNG\r\n....", llm=fake_model(JP_REPLY))


def test_pdf_text_layer_and_scanned_pdf():
    pytest.importorskip("pypdf")
    from pypdf import PdfWriter

    blank = io.BytesIO()
    w = PdfWriter()
    w.add_blank_page(200, 200)
    w.write(blank)
    with pytest.raises(IngestError, match="no text layer"):
        ingest(blank.getvalue(), llm=fake_model(JP_REPLY))
    with pytest.raises(IngestError):
        ingest(b"%PDF-1.4 not really", llm=fake_model(JP_REPLY))


def test_ingest_endpoint_roles_headers_and_remote_model_policy(api, monkeypatch):
    c = api.client
    h = {**api.clinician(), "Content-Type": "application/xml"}
    r = c.post("/$ingest", content=CDA_PT.encode(), headers=h)
    assert r.status_code == 200 and r.headers["x-ingest-source"] == "cda"
    assert r.headers["x-ingest-review"] == "required"
    # the draft can be imported through the normal, validated, audited path
    imp = c.post(
        "/", json=r.json(), headers={**api.system(), "Content-Type": "application/fhir+json"}
    )
    assert imp.status_code == 200, imp.text
    assert all(e["response"]["status"].startswith("201") for e in imp.json()["entry"])
    # roles and size
    assert c.post("/$ingest", content=b"x", headers=api.patient("p1")).status_code == 403
    # free text without a model configured
    monkeypatch.delenv("FHIR_LLM_MODEL", raising=False)
    assert c.post("/$ingest", content=JP_TEXT.encode(), headers=api.clinician()).status_code == 501
    # hosted model configured but not allowed for identifiable documents
    monkeypatch.setenv("FHIR_LLM_MODEL", "m")
    monkeypatch.setenv("FHIR_LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("FHIR_LLM_API_KEY", "k")
    denied = c.post("/$ingest", content=JP_TEXT.encode(), headers=api.clinician())
    assert denied.status_code == 403 and "EHR_INGEST_ALLOW_REMOTE_LLM" in denied.text
    # structured formats never need a model
    ok = c.post(
        "/$ingest",
        content=FHIR_XML.encode(),
        headers={**api.clinician(), "Content-Type": "application/fhir+xml"},
    )
    assert ok.status_code == 200
    api.settings.ingest_max_bytes = 10
    assert c.post("/$ingest", content=FHIR_XML.encode(), headers=api.clinician()).status_code == 413


CDA_MORE = """<ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
 <recordTarget><patientRole><id root="1.2.3" extension="9"/>
  <patient><name><given>Max</given><family>Beispiel</family></name>
  <administrativeGenderCode code="M"/><birthTime value="19800101"/></patient>
  <telecom value="tel:+49301234"/><telecom value="mailto:max@example.org"/></patientRole></recordTarget>
 <component><structuredBody>
  <component><section><code code="48765-2"/>
   <entry><act><entryRelationship><observation><participant><participantRole><playingEntity>
    <code code="256349002" codeSystem="2.16.840.1.113883.6.96" displayName="Erdnuss"/>
   </playingEntity></participantRole></participant></observation></entryRelationship></act></entry></section></component>
  <component><section><code code="11369-6"/>
   <entry><substanceAdministration moodCode="EVN"><effectiveTime value="20230415"/>
    <consumable><manufacturedProduct><manufacturedMaterial>
     <code code="140" codeSystem="2.16.840.1.113883.12.292"/></manufacturedMaterial></manufacturedProduct></consumable>
   </substanceAdministration></entry>
   <entry><substanceAdministration moodCode="EVN"><consumable><manufacturedProduct><manufacturedMaterial>
     <code code="21" codeSystem="2.16.840.1.113883.12.292"/></manufacturedMaterial></manufacturedProduct></consumable>
   </substanceAdministration></entry></section></component>
  <component><section><code code="30954-2"/>
   <entry><organizer><component><observation><code code="2345-7" codeSystem="2.16.840.1.113883.6.1"/>
     <effectiveTime value="20240301103000+0100"/><value xsi:type="PQ" value="5.4" unit="mmol/L"/></observation></component>
    <component><observation><code code="1234-5" codeSystem="2.16.840.1.113883.6.1"/></observation></component>
   </organizer></entry></section></component>
  <component><section><code code="47519-4"/>
   <entry><procedure><code code="80146002" codeSystem="2.16.840.1.113883.6.96" displayName="Appendektomie"/>
    <effectiveTime value="20150620"/></procedure></entry></section></component>
 </structuredBody></component></ClinicalDocument>"""


def test_cda_allergies_immunizations_results_procedures_and_timezones():
    r = ingest(CDA_MORE.encode())
    t = types(r.bundle)
    assert t.count("AllergyIntolerance") == 1 and t.count("Immunization") == 1
    assert "Procedure" in t and "Observation" in t
    obs = next(
        e["resource"] for e in r.bundle["entry"] if e["resource"]["resourceType"] == "Observation"
    )
    assert obs["effectiveDateTime"] == "2024-03-01T10:30:00+01:00"
    assert obs["valueQuantity"]["unit"] == "mmol/L"
    pat = r.bundle["entry"][0]["resource"]
    assert pat["gender"] == "male" and pat["birthDate"] == "1980-01-01"
    assert {x["system"] for x in pat["telecom"]} == {"phone", "email"}
    assert any("without vaccine code or date" in w for w in r.warnings)
    assert any("without a usable value" in w for w in r.warnings)


FULL_REPLY = {
    "language": "de",
    "patient": {
        "family": "Beispiel",
        "given": ["Max"],
        "gender": "male",
        "identifiers": [{"system": "KVNR", "value": "A123456789"}],
    },
    "allergies": [{"text": "Erdnuss", "system": "snomed", "code": "256349002"}],
    "medications": [{"text": "Ramipril 5 mg", "dosage": "1x täglich"}],
    "observations": [{"text": "Befund", "value": "unauffällig"}],
    "immunizations": [
        {"text": "Grippe", "system": "CVX", "code": "140", "date": "2023-10-01"},
        {"text": "Tetanus"},
    ],
    "procedures": [{"text": "Blinddarm-OP", "date": "2015-06-20"}],
}


def test_extraction_covers_all_sections_and_idempotent_patient_match():
    r = ingest("irgendein Text".encode("utf-16"), llm=fake_model(FULL_REPLY))
    t = types(r.bundle)
    for rtype in ("AllergyIntolerance", "MedicationStatement", "Immunization", "Procedure"):
        assert rtype in t
    assert (
        r.bundle["entry"][0]["request"]["ifNoneExist"]
        == "identifier=urn:example:ingest:kvnr|A123456789"
    )
    med = next(
        e["resource"]
        for e in r.bundle["entry"]
        if e["resource"]["resourceType"] == "MedicationStatement"
    )
    assert med["status"] == "unknown" and med["dosage"][0]["text"] == "1x täglich"
    assert any("Immunization without a date" in w for w in r.warnings)


def test_text_decoding_and_truncation():
    from fhir_ehr.ingest import text

    assert text.from_bytes("Größe".encode("cp1252")) == "Größe"
    assert text.from_bytes("日本語".encode("shift_jis"), "shift_jis") == "日本語"
    assert text.from_bytes(b"abc", "no-such-charset") == "abc"
    long = ("x" * (text.MAX_CHARS + 10)).encode()
    r = ingest(long, llm=fake_model({"patient": {"family": "A"}}))
    assert any("truncated" in w for w in r.warnings)
