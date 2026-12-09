# ruff: noqa: E501
"""The integration manual the assistant hands out, generated from the running server's own settings."""

from __future__ import annotations

import json
from typing import Any

from fhir_ehr.config import Settings

Section = dict[str, str]


def _t(lang: str, en: str, pt: str) -> str:
    return pt if lang == "pt" else en


def build(lang: str, settings: Settings) -> dict[str, Any]:
    u = settings.base_url.rstrip("/")
    demo = settings.auth_mode == "builtin" and settings.enable_demo_auth
    mcp_cfg = json.dumps(
        {
            "mcpServers": {
                "fhir-patient-record": {
                    "command": "fhir-ehr-mcp",
                    "env": {
                        "FHIR_BASE_URL": u,
                        "FHIR_TOKEN": "<bearer token>",
                        "FHIR_MCP_DEID_ONLY": "1",
                    },
                }
            }
        },
        indent=2,
    )
    s: list[Section] = []

    s.append(
        {
            "title": _t(lang, "1. Discover the server", "1. Descobrir o servidor"),
            "body": _t(
                lang,
                "Everything is plain HTTPS + JSON (FHIR R4). The server describes itself, so a client can configure itself.",
                "Tudo é HTTPS + JSON puro (FHIR R4). O servidor descreve a si mesmo, então o cliente pode se configurar sozinho.",
            ),
            "code": f"GET {u}/metadata                              # CapabilityStatement\nGET {u}/.well-known/smart-configuration       # auth endpoints and scopes\nGET {u}/docs                                  # interactive OpenAPI\nGET {u}/openapi.json                          # machine-readable API",
        }
    )

    if settings.auth_mode == "oidc":
        auth_body = _t(
            lang,
            f"This server validates tokens from your identity provider (issuer {settings.oidc_issuer or settings.jwt_issuer}, audience {settings.jwt_audience}). Send the access token as a Bearer header. Roles come from the `roles` claim, scopes from `scope` (SMART v1/v2: patient/*.rs, user/Observation.rs, system/*.cruds).",
            f"Este servidor valida tokens do seu provedor de identidade (emissor {settings.oidc_issuer or settings.jwt_issuer}, audiência {settings.jwt_audience}). Envie o token de acesso no cabeçalho Bearer. Os papéis vêm da claim `roles` e os escopos de `scope` (SMART v1/v2: patient/*.rs, user/Observation.rs, system/*.cruds).",
        )
        auth_code = "Authorization: Bearer <access token>"
    elif settings.auth_mode == "disabled":
        auth_body = _t(
            lang,
            "Authentication is DISABLED on this server (development only): every call acts as a privileged user. Never run like this with real data.",
            "A autenticação está DESLIGADA neste servidor (só desenvolvimento): toda chamada age como usuário privilegiado. Nunca rode assim com dados reais.",
        )
        auth_code = "# no header needed in this mode"
    else:
        auth_body = _t(
            lang,
            "Tokens are JWTs. This server has a built-in demo authorisation server (development only); in production switch to your OIDC provider (EHR_AUTH_MODE=oidc).",
            "Os tokens são JWTs. Este servidor tem um servidor de autorização de demonstração embutido (só desenvolvimento); em produção troque para o seu provedor OIDC (EHR_AUTH_MODE=oidc).",
        )
        auth_code = (
            f"curl -s -X POST {u}/auth/token \\\n  -d 'grant_type=password&username=dr.alves&password=<demo password>'\n# then: Authorization: Bearer <access_token>\n# demo users: dr.alves, dr.costa (clinician), researcher, auditor, admin, patient (+patient=<id>), importer (client_credentials)"
            if demo
            else "Authorization: Bearer <access token>"
        )
    s.append(
        {
            "title": _t(lang, "2. Authenticate", "2. Autenticar"),
            "body": auth_body,
            "code": auth_code,
        }
    )

    s.append(
        {
            "title": _t(lang, "3. Read, search, write", "3. Ler, buscar, gravar"),
            "body": _t(
                lang,
                "Standard FHIR REST. Writes are validated (structure, required bindings, invariants) and versioned; use ETag/If-Match to avoid lost updates (412 on mismatch). Search supports chaining, _has, _include/_revinclude, sorting and paging.",
                "REST FHIR padrão. As gravações são validadas (estrutura, vínculos obrigatórios, invariantes) e versionadas; use ETag/If-Match para evitar perda de atualização (412 se a versão não bate). A busca aceita encadeamento, _has, _include/_revinclude, ordenação e paginação.",
            ),
            "code": f'GET  {u}/Patient?family=silva&birthdate=ge1980&_count=10\nGET  {u}/Observation?patient=<id>&code=8867-4&_sort=-date&_include=Observation:patient\nPOST {u}/Patient            (Content-Type: application/fhir+json)\nPUT  {u}/Patient/<id>       (If-Match: W/"3")\nGET  {u}/Patient/<id>/_history\nPOST {u}/Patient            (If-None-Exist: identifier=<system>|<value>)   # create only if new',
        }
    )

    s.append(
        {
            "title": _t(
                lang, "4. Load data in bulk (Bundles)", "4. Carregar dados em lote (Bundles)"
            ),
            "body": _t(
                lang,
                f"POST a transaction Bundle to the base URL: all-or-nothing, up to {settings.max_bundle_entries} entries, with urn:uuid and conditional references resolved. A batch Bundle isolates each entry.",
                f"Envie um Bundle de transação para a URL base: tudo ou nada, até {settings.max_bundle_entries} entradas, com urn:uuid e referências condicionais resolvidas. Um Bundle batch isola cada entrada.",
            ),
            "code": f'POST {u}/   (Content-Type: application/fhir+json)\n{{ "resourceType": "Bundle", "type": "transaction", "entry": [ ... ] }}',
        }
    )

    s.append(
        {
            "title": _t(
                lang,
                "5. Bring in documents from other systems",
                "5. Trazer documentos de outros sistemas",
            ),
            "body": _t(
                lang,
                "Send any supported document, in any language, to $ingest. You get a DRAFT transaction Bundle (nothing is stored); review it, then POST it to the base URL. Supported: FHIR JSON/XML (any country profile), HL7 CDA/C-CDA, HL7 v2 (ADT^A01, ORU^R01), text and text-based PDF (needs a language model). Also: $convert-hl7v2 and $convert-legacy-csv, and a Brazilian RNDS mapper.",
                "Envie qualquer documento suportado, em qualquer idioma, para $ingest. Você recebe um Bundle de transação RASCUNHO (nada é gravado); revise e depois envie para a URL base. Suportados: FHIR JSON/XML (perfil de qualquer país), HL7 CDA/C-CDA, HL7 v2 (ADT^A01, ORU^R01), texto e PDF com camada de texto (precisa de modelo de linguagem). Também: $convert-hl7v2, $convert-legacy-csv e o mapeador da RNDS brasileira.",
            ),
            "code": f"curl -s -X POST '{u}/$ingest' -H \"Authorization: Bearer $TOKEN\" \\\n  -H 'Content-Type: application/xml' --data-binary @summary.cda.xml > draft.json\n# headers: X-Ingest-Source, X-Ingest-Language, X-Ingest-Review, X-Conversion-Warnings\ncurl -s -X POST {u}/ -H \"Authorization: Bearer $TOKEN\" \\\n  -H 'Content-Type: application/fhir+json' --data-binary @draft.json",
        }
    )

    s.append(
        {
            "title": _t(lang, "6. Patient operations", "6. Operações do paciente"),
            "body": _t(
                lang,
                "$everything lists the whole compartment, $summary returns an International Patient Summary (IPS) document, $deidentify returns an anonymised or pseudonymised copy (researcher/system roles).",
                "$everything lista o compartimento inteiro, $summary devolve um documento International Patient Summary (IPS), $deidentify devolve cópia anonimizada ou pseudonimizada (papéis researcher/system).",
            ),
            "code": f"GET {u}/Patient/<id>/$everything\nGET {u}/Patient/<id>/$summary\nGET {u}/Patient/<id>/$deidentify?mode=anonymize     # or pseudonymize\nGET {u}/CodeSystem/$lookup?system=http://snomed.info/sct&code=44054006\nGET {u}/ValueSet/$expand?url=...&filter=diabetes",
        }
    )

    s.append(
        {
            "title": _t(
                lang, "7. Privacy, consent and audit", "7. Privacidade, consentimento e auditoria"
            ),
            "body": _t(
                lang,
                f"Access is limited by role, SMART scope and patient compartment, then by the patient's Consent ({settings.consent_policy} policy). A clinician can override a denial in an emergency with the X-Break-Glass header (a reason is mandatory and the access is flagged). Every access writes an AuditEvent in the same transaction; every change writes a Provenance. Read them like any resource.",
                f"O acesso é limitado por papel, escopo SMART e compartimento do paciente, e depois pelo Consent do paciente (política {settings.consent_policy}). Um clínico pode superar uma negação em emergência com o cabeçalho X-Break-Glass (o motivo é obrigatório e o acesso fica sinalizado). Todo acesso grava um AuditEvent na mesma transação; toda alteração grava um Provenance. Leia-os como qualquer recurso.",
            ),
            "code": f"GET {u}/AuditEvent?entity=Patient/<id>&_sort=-date     # auditor role\nGET {u}/Patient/<id>   (X-Break-Glass: <reason>)        # clinician, emergency only",
        }
    )

    s.append(
        {
            "title": _t(
                lang, "8. Use it from an AI assistant (MCP)", "8. Usar de um assistente de IA (MCP)"
            ),
            "body": _t(
                lang,
                "The MCP server is a read-only client of this API. Add it to Claude Desktop (or any MCP client). Tools: search_resources, get_resource, patient_summary, patient_everything, deidentified_record, lookup_code, ingest_document and, with a model configured, ask_about_patient. FHIR_MCP_DEID_ONLY=1 exposes only de-identified tools.",
                "O servidor MCP é um cliente somente leitura desta API. Adicione ao Claude Desktop (ou outro cliente MCP). Ferramentas: search_resources, get_resource, patient_summary, patient_everything, deidentified_record, lookup_code, ingest_document e, com modelo configurado, ask_about_patient. FHIR_MCP_DEID_ONLY=1 expõe só as ferramentas desidentificadas.",
            ),
            "code": mcp_cfg,
        }
    )

    s.append(
        {
            "title": _t(lang, "9. Choose the language model", "9. Escolher o modelo de linguagem"),
            "body": _t(
                lang,
                "Optional, and your choice: a local model (Ollama, llama.cpp, LM Studio, vLLM) keeps everything on your machine; OpenAI, Anthropic and Gemini work with an API key. The model only ever sees de-identified text, except in document ingestion, where a hosted model is refused unless you set EHR_INGEST_ALLOW_REMOTE_LLM=true.",
                "Opcional, e a escolha é sua: um modelo local (Ollama, llama.cpp, LM Studio, vLLM) mantém tudo na sua máquina; OpenAI, Anthropic e Gemini funcionam com chave de API. O modelo só vê texto desidentificado, exceto na ingestão de documentos, onde modelo hospedado é recusado a menos que você defina EHR_INGEST_ALLOW_REMOTE_LLM=true.",
            ),
            "code": "FHIR_LLM_PROVIDER=openai-compatible   # | openai | anthropic | gemini\nFHIR_LLM_MODEL=llama3.1:8b\nFHIR_LLM_BASE_URL=http://localhost:11434/v1\nFHIR_LLM_API_KEY=            # hosted providers only",
        }
    )

    s.append(
        {
            "title": _t(lang, "10. Errors and limits", "10. Erros e limites"),
            "body": _t(
                lang,
                "Errors are FHIR OperationOutcome (issue[].diagnostics tells you why): 400 invalid, 401 no/invalid token, 403 not allowed (role, scope, consent), 404/410 missing or deleted, 409 conflict, 412 version mismatch, 413 too large, 422 cannot process. Not for clinical use; synthetic data only. Not implemented: bulk $export, Subscriptions, composite search parameters, scanned-image OCR.",
                "Os erros são OperationOutcome FHIR (issue[].diagnostics diz o motivo): 400 inválido, 401 sem token/token inválido, 403 não permitido (papel, escopo, consentimento), 404/410 inexistente ou apagado, 409 conflito, 412 versão não bate, 413 grande demais, 422 não processável. Não é para uso clínico; apenas dados sintéticos. Não implementado: $export em massa, Subscriptions, parâmetros de busca compostos, OCR de imagens escaneadas.",
            ),
            "code": f"GET {u}/health   GET {u}/ready",
        }
    )

    title = _t(
        lang, "fhir-patient-record: integration manual", "fhir-patient-record: manual de integração"
    )
    md = [f"# {title}", "", f"Base URL: `{u}`", ""]
    for sec in s:
        md += [f"## {sec['title']}", "", sec["body"], "", "```", sec["code"], "```", ""]
    return {"title": title, "sections": s, "markdown": "\n".join(md)}
