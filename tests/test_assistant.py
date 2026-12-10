from __future__ import annotations

import json
from typing import Any

import pytest
from tests.conftest import obs_doc, patient_doc

from fhir_ehr.assistant.intent import lang_of, parse


def chat(api, headers, message, **extra: Any) -> dict[str, Any]:
    r = api.client.post("/assistant/chat", json={"message": message, **extra}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def two(api):
    s = api.system()
    a = api.client.post("/Patient", json=patient_doc("Teixeira", "Marcos"), headers=s).json()["id"]
    b = api.client.post("/Patient", json=patient_doc("Teixeira", "Lucia"), headers=s).json()["id"]
    c = api.client.post("/Patient", json=patient_doc("Okafor", "Ada"), headers=s).json()["id"]
    api.client.post("/Observation", json=obs_doc(a), headers=s)
    return a, b, c


def test_intent_parsing_in_both_languages():
    assert parse("resumo da Maria Silva").name == "summary"
    assert parse("resumo da Maria Silva").name_query == "Maria Silva"
    assert parse("find patients named Silva").name_query == "Silva"
    assert parse("quantos pacientes?").name == "count"
    assert parse("anonimize João").name == "deidentify"
    assert parse("pseudonymize Ada").mode == "pseudonymize"
    assert parse("code 44054006").code == "44054006"
    assert parse("is he on warfarin?").name == "ask"
    assert (
        parse("what is the difference between pseudonymisation and anonymisation?").name
        == "explain"
    )
    assert parse("como funciona o consentimento?").name == "explain"
    assert parse("how many patients").name == "count"
    assert parse("Maria Silva").name == "search"
    assert parse("???!").name == "unknown"
    assert parse("").name == "help"
    assert lang_of("quantos pacientes") == "pt" and lang_of("how many patients") == "en"
    assert lang_of("zzz", "pt") == "pt"
    assert lang_of("how do I integrate with this system?") == "en"
    assert lang_of("como integro com o sistema?", "en") == "pt"


def test_page_assets_csp_and_root_redirect(api):
    for path, ctype in (
        ("/assistant", "text/html"),
        ("/assistant/app.js", "javascript"),
        ("/assistant/app.css", "text/css"),
    ):
        r = api.client.get(path)
        assert r.status_code == 200 and ctype in r.headers["content-type"]
        assert "script-src 'self'" in r.headers["content-security-policy"]
    assert "Clinical Assistant" in api.client.get("/assistant").text
    r = api.client.get("/", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "/assistant"


def test_chat_requires_authentication(api):
    assert api.client.post("/assistant/chat", json={"message": "help"}).status_code == 401


def test_help_count_search_code(api, two):
    h = api.clinician()
    assert "find patients" in chat(api, h, "help")["say"]
    assert (
        "ajuda" in chat(api, h, "o que você faz")["say"].lower()
        or "Eu sei" in chat(api, h, "o que você faz")["say"]
    )
    n = chat(api, h, "quantos pacientes")
    assert n["lang"] == "pt" and "3 pacientes" in n["say"]
    found = chat(api, h, "find Teixeira")
    assert found["mood"] == "happy" and len(found["cards"][0]["items"]) == 2
    nope = chat(api, h, "find Zzzyx")
    assert nope["mood"] == "sad"
    code = chat(api, h, "code 44054006")
    assert code["cards"][0]["hits"][0]["display"]
    assert chat(api, h, "code 99999999")["mood"] == "sad"
    assert chat(api, h, "%%%")["mood"] == "sad"


def test_patient_resolution_choice_context_and_actions(api, two):
    a, _, c = two
    h = api.clinician()
    amb = chat(api, h, "summary of Teixeira")
    assert amb["mood"] == "surprised" and len(amb["choices"]) == 2
    s = chat(api, h, "summary of Teixeira", patient_id=a)
    assert s["patient"]["id"] == a and s["cards"][0]["type"] == "summary"
    vitals = next(sec for sec in s["cards"][0]["sections"] if sec["title"] == "Vital Signs")
    assert vitals["items"] and not vitals["empty"]
    # a name overrides the context; no name uses the context
    assert chat(api, h, "resumo de Ada Okafor", context_patient_id=a)["patient"]["id"] == c
    assert (
        chat(api, h, "everything", context_patient_id=a)["cards"][0]["counts"]["Observation"] == 1
    )
    assert chat(api, h, "resumo")["mood"] == "surprised"  # which patient?


def test_deidentify_card_has_no_identity(api, two):
    a, _, _ = two
    r = chat(api, api.role("researcher"), "anonimize Marcos Teixeira", patient_id=a)
    denied = chat(api, api.clinician(), "anonimize", patient_id=a)
    assert denied["mood"] == "sad"
    card = r["cards"][0]
    assert card["type"] == "deid" and card["resources"] >= 2
    blob = json.dumps(card)
    assert "Teixeira" not in blob and "Marcos" not in blob


def test_authorisation_is_the_callers_not_fius(api, two):
    a, b, _ = two
    own = chat(api, api.patient(a), "summary", patient_id=a)
    assert own["mood"] == "happy"
    other = chat(api, api.patient(a), "summary", patient_id=b)
    assert other["mood"] == "sad" and "not allowed" in other["say"]
    # the access was audited
    ev = api.client.get("/AuditEvent?_count=50", headers=api.role("auditor")).json()
    assert ev["total"] > 0


def test_ask_uses_gateway_and_blocks_leaks(api, two, monkeypatch):
    a, _, _ = two
    h = api.clinician()
    monkeypatch.delenv("FHIR_LLM_MODEL", raising=False)
    assert "FHIR_LLM_MODEL" in chat(api, h, "ask: is he stable?", patient_id=a)["say"]
    sent: list[str] = []

    def fake_from_env(env=None):
        def complete(prompt: str) -> str:
            sent.append(prompt)
            return "Probably yes."

        return complete

    monkeypatch.setattr("fhir_ehr.assistant.routes.providers.from_env", fake_from_env)
    ok = chat(api, h, "ask: is he stable?", patient_id=a)
    assert ok["cards"][0]["text"] == "Probably yes." and "Teixeira" not in sent[0]
    blocked = chat(api, h, "ask: is Teixeira stable?", patient_id=a)
    assert blocked["cards"][0]["type"] == "blocked" and len(sent) == 1
    assert "Preciso" not in chat(api, h, "pergunte", patient_id=a)["say"]


def test_model_planner_fallback_is_local_only_by_default(api, two, monkeypatch):
    h = api.clinician()
    plan = '{"intent": "count", "name": null, "code": null}'
    monkeypatch.setattr(
        "fhir_ehr.assistant.routes.providers.from_env", lambda env=None: lambda p: plan
    )
    monkeypatch.setattr("fhir_ehr.assistant.routes.providers.env_is_local", lambda env=None: False)
    assert chat(api, h, "!!! zorp zorp")["mood"] == "sad"  # hosted model refused
    api.settings.assistant_allow_remote_llm = True
    assert "3" in chat(api, h, "!!! zorp zorp")["say"]
    monkeypatch.setattr(
        "fhir_ehr.assistant.routes.providers.from_env", lambda env=None: lambda p: "not json"
    )
    assert chat(api, h, "!!! zorp zorp")["mood"] == "sad"


def test_integration_manual_by_chat_and_as_public_markdown(api, settings):
    assert parse("how do I integrate with this system?").name == "integrate"
    assert parse("quero o manual de integração").name == "integrate"
    r = chat(api, api.clinician(), "how do I integrate with this system?")
    card = r["cards"][0]
    assert card["type"] == "manual" and len(card["sections"]) >= 9
    assert "/assistant/manual.md" in r["say"]
    text = json.dumps(card)
    assert "$ingest" in text and "fhir-ehr-mcp" in text and "X-Break-Glass" in text
    assert "demo-password" not in text  # the demo password itself is never printed
    pt = chat(api, api.clinician(), "como integro com vocês?")
    assert pt["lang"] == "pt" and "manual de integração" in pt["cards"][0]["title"]
    md = api.client.get("/assistant/manual.md?lang=pt")  # no token: it only describes the API
    assert md.status_code == 200 and md.text.startswith("# fhir-patient-record: manual")
    assert "http://testserver" in md.text


def test_manual_adapts_to_auth_mode():
    from fhir_ehr.assistant import manual
    from fhir_ehr.config import Settings

    oidc = manual.build("en", Settings(auth_mode="oidc", oidc_issuer="https://idp.example"))
    assert "https://idp.example" in oidc["markdown"] and "/auth/token" not in oidc["markdown"]
    off = manual.build("en", Settings(auth_mode="disabled"))
    assert "DISABLED" in off["markdown"]
    demo = manual.build("pt", Settings(auth_mode="builtin", enable_demo_auth=True))
    assert "/auth/token" in demo["markdown"]


def test_static_assets_and_demo_tour_sample(api):
    assert api.client.get("/assistant/config").json()["demo"] is True
    sample = api.client.get("/assistant/sample.xml")
    assert sample.status_code == 200 and "ClinicalDocument" in sample.text
    page = api.client.get("/assistant")
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert "<script>" not in page.text  # no inline script: the CSP would block it
    # the bundled sample really is readable by the importer, so the tour never dead-ends
    r = api.client.post(
        "/$ingest",
        content=sample.content,
        headers={**api.system(), "Content-Type": "application/xml"},
    )
    assert r.status_code == 200, r.text
    kinds = {e["resource"]["resourceType"] for e in r.json()["entry"]}
    assert {"Patient", "Condition", "AllergyIntolerance", "DocumentReference"} <= kinds


def test_open_questions_use_the_documentation_not_patient_data(api, monkeypatch):
    from fhir_ehr.assistant import knowledge

    seen: list[str] = []
    monkeypatch.setenv("FHIR_LLM_MODEL", "m")
    monkeypatch.setenv("FHIR_LLM_PROVIDER", "openai-compatible")  # local by default
    monkeypatch.setattr(
        knowledge.providers,
        "from_env",
        lambda *_: (
            lambda p: (
                seen.append(p) or '{"intent": "explain"}'
                if "Classify" in p
                else (seen.append(p) or "Consent is enforced per patient.")
            )
        ),
    )
    r = chat(api, api.clinician(), "how does consent work in this system?")
    assert r["say"] == "Consent is enforced per patient."
    prompt = next(p for p in seen if "=== QUESTION ===" in p)
    assert "=== README ===" in prompt and "INTEGRATION MANUAL" in prompt
    assert "Teixeira" not in prompt  # no patient data ever reaches the model on this path


def test_open_questions_without_a_model_say_so(api, monkeypatch):
    monkeypatch.delenv("FHIR_LLM_MODEL", raising=False)
    assert parse("how does consent work?").name in ("unknown", "ask", "explain")
    r = chat(api, api.clinician(), "explain how consent works in this system")
    assert r["cards"] == [] and r["say"]


def test_bundled_readme_is_in_sync():
    from pathlib import Path

    root = Path(__file__).parent.parent / "README.md"
    packaged = Path(__file__).parent.parent / "src/fhir_ehr/assistant/knowledge/README.md"
    assert root.read_text(encoding="utf-8") == packaged.read_text(encoding="utf-8")
