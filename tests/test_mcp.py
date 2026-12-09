from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from mcp.server.fastmcp.exceptions import ToolError
from tests.conftest import obs_doc, patient_doc

from fhir_ehr.deid import providers
from fhir_ehr.mcp_server import build_server


def call(server: Any, name: str, **args: Any) -> Any:
    out = asyncio.run(server.call_tool(name, args))
    content = out[0] if isinstance(out, tuple) else out
    text = "".join(c.text for c in content)
    try:
        return json.loads(text)
    except ValueError:
        return text


@pytest.fixture
def seeded(api):
    sysh = api.system()
    pid = api.client.post("/Patient", json=patient_doc("Teixeira", "Marcos"), headers=sysh).json()[
        "id"
    ]
    api.client.post("/Observation", json=obs_doc(pid), headers=sysh)
    return pid


def client_for(api, headers: dict[str, str]) -> httpx.Client:
    return TestClient(api.client.app, headers=headers)


def test_tools_are_listed_and_read_only(api):
    server = build_server(client_for(api, api.system()))
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert {"search_resources", "get_resource", "patient_summary", "deidentified_record"} <= names
    assert not {n for n in names if n.startswith(("create", "update", "delete"))}
    assert "ask_about_patient" not in names


def test_search_and_read(api, seeded):
    server = build_server(client_for(api, api.clinician()))
    found = call(server, "search_resources", resource_type="Patient", query="family=teixeira")
    assert found["total"] == 1 and found["results"][0]["id"] == seeded
    obs = call(server, "search_resources", resource_type="Observation", query=f"patient={seeded}")
    assert obs["returned"] == 1
    assert call(server, "get_resource", resource_type="Patient", resource_id=seeded)["id"] == seeded
    assert call(server, "patient_summary", patient_id=seeded)["resourceType"] == "Bundle"


def test_server_side_authorisation_still_applies(api, seeded):
    other = api.client.post("/Patient", json=patient_doc("Outra"), headers=api.system()).json()[
        "id"
    ]
    server = build_server(client_for(api, api.patient(seeded)))
    with pytest.raises(ToolError, match="403"):
        call(server, "get_resource", resource_type="Patient", resource_id=other)


def test_deid_only_mode_hides_identifying_tools(api, seeded):
    server = build_server(client_for(api, api.role("researcher")), deid_only=True)
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert "get_resource" not in names and "deidentified_record" in names
    out = call(server, "deidentified_record", patient_id=seeded)
    assert "Teixeira" not in json.dumps(out)


def test_ask_about_patient_sends_only_deidentified_text(api, seeded):
    seen: list[str] = []

    def fake_llm(prompt: str) -> str:
        seen.append(prompt)
        return "ok"

    server = build_server(client_for(api, api.clinician()), llm=fake_llm, pseudonym_key=b"k")
    assert call(server, "ask_about_patient", patient_id=seeded, question="Summarise") == "ok"
    assert seen and "Teixeira" not in seen[0] and seeded not in seen[0]
    with pytest.raises(ToolError, match="Blocked"):
        call(server, "ask_about_patient", patient_id=seeded, question="Is Teixeira stable?")
    assert len(seen) == 1


def test_openai_compatible_provider_and_env():
    sent: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent["url"] = str(request.url)
        sent["auth"] = request.headers.get("authorization")
        sent["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    complete = providers.openai_compatible("http://localhost:11434/v1/", "llama3.1:8b", client=http)
    assert complete("q") == "hi"
    assert sent["url"] == "http://localhost:11434/v1/chat/completions"
    assert sent["auth"] is None and sent["body"]["model"] == "llama3.1:8b"
    with pytest.raises(providers.LLMNotConfigured):
        providers.from_env({})
    assert callable(providers.from_env({"FHIR_LLM_MODEL": "m"}))
    assert providers.is_local("http://localhost:11434/v1")
    assert not providers.is_local("https://api.example.com/v1")


def test_anthropic_and_gemini_providers_and_env_selection():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "anthropic" in request.url.host:
            return httpx.Response(200, json={"content": [{"type": "text", "text": "a"}]})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "g"}]}}]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    assert providers.anthropic("m1", "k1", client=http)("q") == "a"
    assert providers.gemini("m2", "k2", client=http)("q") == "g"
    assert seen[0].headers["x-api-key"] == "k1" and seen[0].url.path == "/v1/messages"
    assert seen[1].headers["x-goog-api-key"] == "k2"
    assert seen[1].url.path.endswith("/models/m2:generateContent")
    for provider in ("anthropic", "gemini", "openai"):
        env = {"FHIR_LLM_PROVIDER": provider, "FHIR_LLM_MODEL": "m"}
        with pytest.raises(providers.LLMNotConfigured, match="API_KEY"):
            providers.from_env(env)
        assert callable(providers.from_env({**env, "FHIR_LLM_API_KEY": "k"}))
    with pytest.raises(providers.LLMNotConfigured, match="Unknown"):
        providers.from_env({"FHIR_LLM_PROVIDER": "x", "FHIR_LLM_MODEL": "m"})


def test_ingest_document_tool_returns_a_draft_and_stores_nothing(api):
    import base64

    from tests.test_ingest import CDA_PT

    server = build_server(client_for(api, api.clinician()))
    out = call(
        server,
        "ingest_document",
        content_base64=base64.b64encode(CDA_PT.encode()).decode(),
        content_type="application/xml",
    )
    assert out["source"] == "cda" and out["resources"]["Patient"] == 1
    assert api.client.get("/Patient", headers=api.system()).json().get("total", 0) == 0
    with pytest.raises(ToolError, match="base64"):
        call(server, "ingest_document", content_base64="***")
