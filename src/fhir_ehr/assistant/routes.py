# ruff: noqa: E501
"""``GET /assistant`` (the mascot page) and ``POST /assistant/chat`` (what it can do).

The chat endpoint is an ordinary authenticated API call: the caller's token decides what the assistant may
see, and every action is audited like any other access. Patient data never goes to a language
model except through :class:`LLMGateway` (de-identified, leak-checked).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from fhir_ehr.api.deps import get_principal, operate
from fhir_ehr.assistant import actions, knowledge, manual
from fhir_ehr.assistant.intent import INTENTS, Intent, lang_of, parse
from fhir_ehr.deid import providers
from fhir_ehr.deid.llm_guard import LLMGateway
from fhir_ehr.fhir.errors import FhirError
from fhir_ehr.security.principal import Principal
from fhir_ehr.service import FhirService

router = APIRouter()
Auth = Annotated[Principal, Depends(get_principal)]
STATIC = Path(__file__).parent / "static"
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

TEXT: dict[str, dict[str, str]] = {
    "en": {
        "manual": "Here is the integration manual for this exact server. It is also at {url}.",
        "help": "I can: find patients by name, show a patient's summary or whole record, "
        "de-identify a record, look up a medical code, count patients, read a document "
        "(drop a file on me), answer questions about a patient and explain how to integrate "
        "with this system (ask me for the manual).",
        "count": "There are {n} patients in this system.",
        "none": "I could not find a patient called “{q}”.",
        "which": "I found {n} patients. Which one?",
        "found": "Found {n}.",
        "need_patient": "Which patient? Tell me a name, or pick one first.",
        "summary": "Here is the summary of {name}.",
        "everything": "{name} has {n} records in total.",
        "deid": "Done: a {mode} copy of {name}'s record, {n} resources. Names and ids are gone.",
        "code": "That code is {display} ({system}).",
        "nocode": "I do not know the code {code}; my terminology is only a small subset.",
        "forbidden": "I am not allowed to do that: {why}",
        "no_explain": "I can only answer open questions about the system when a language model is configured. Ask me for the manual, or read the README.",
        "unknown": "I did not get that. Say “help” to see what I can do.",
        "no_model": "I need a language model for that. Set FHIR_LLM_MODEL (a local one works).",
        "need_q": "Ask me something about a patient, for example “is the patient on blood thinners?”.",
        "answer": "Here is what I think (from the de-identified record):",
        "blocked": "I stopped before asking the model: identifiers would have leaked.",
    },
    "pt": {
        "manual": "Aqui está o manual de integração deste servidor. Ele também está em {url}.",
        "help": "Eu sei: buscar pacientes por nome, mostrar o resumo ou o prontuário inteiro, "
        "desidentificar um prontuário, consultar um código médico, contar pacientes, "
        "ler um documento (arraste um arquivo aqui), responder perguntas sobre um paciente e "
        "explicar como integrar com este sistema (peça o manual).",
        "count": "Há {n} pacientes neste sistema.",
        "none": "Não encontrei nenhum paciente chamado “{q}”.",
        "which": "Encontrei {n} pacientes. Qual deles?",
        "found": "Encontrei {n}.",
        "need_patient": "Qual paciente? Diga um nome ou escolha um antes.",
        "summary": "Aqui está o resumo de {name}.",
        "everything": "{name} tem {n} registros no total.",
        "deid": "Pronto: cópia {mode} do prontuário de {name}, {n} recursos. Nomes e ids saíram.",
        "code": "Esse código é {display} ({system}).",
        "nocode": "Não conheço o código {code}; minha terminologia é só um subconjunto pequeno.",
        "forbidden": "Não tenho permissão para isso: {why}",
        "no_explain": "Só consigo responder perguntas abertas sobre o sistema com um modelo de linguagem configurado. Peça o manual ou leia o README.",
        "unknown": "Não entendi. Diga “ajuda” para ver o que eu sei fazer.",
        "no_model": "Preciso de um modelo de linguagem para isso. Configure FHIR_LLM_MODEL (um local serve).",
        "need_q": "Pergunte algo sobre um paciente, por exemplo “ele usa anticoagulante?”.",
        "answer": "Isto é o que eu acho (a partir do prontuário desidentificado):",
        "blocked": "Parei antes de perguntar ao modelo: identificadores vazariam.",
    },
}
MODE_PT = {"anonymize": "anonimizada", "pseudonymize": "pseudonimizada"}


class ChatIn(BaseModel):
    message: str = Field(max_length=600)
    patient_id: str | None = Field(default=None, max_length=64)  # explicit choice (wins)
    context_patient_id: str | None = Field(default=None, max_length=64)  # last patient discussed
    lang: str | None = Field(default=None, pattern="^(en|pt)$")


def _reply(lang: str, say: str, mood: str, **extra: Any) -> dict[str, Any]:
    return {"lang": lang, "say": say, "mood": mood, "cards": [], "choices": [], **extra}


def _plan_with_model(message: str, settings: Any) -> Intent | None:
    """Fallback for phrasings the rules do not know. Sends only the user's sentence."""
    try:
        complete = providers.from_env()
    except providers.LLMNotConfigured:
        return None
    if not providers.env_is_local() and not settings.assistant_allow_remote_llm:
        return None
    prompt = (
        "Classify the request for a medical-records assistant. Reply ONLY with JSON "
        '{"intent": one of ' + json.dumps(INTENTS) + ', "name": patient name or null, '
        '"code": medical code or null}. Use "explain" for any question about how this system works, what it supports, its security, standards or configuration (not about one patient).\nRequest: '
        + message
    )
    try:
        reply = complete(prompt)
        data = json.loads(reply[reply.index("{") : reply.rindex("}") + 1])
    except (ValueError, httpx.HTTPError):
        return None
    if not isinstance(data, dict) or data.get("intent") not in INTENTS:
        return None
    return Intent(
        data["intent"],
        name_query=data.get("name") or None,
        code=data.get("code") or None,
        question=message,
    )


def _resolve(
    svc: FhirService, intent: Intent, body: ChatIn, t: dict[str, str], lang: str
) -> tuple[str | None, dict[str, Any] | None]:
    if body.patient_id:
        return body.patient_id, None
    if intent.name_query:
        found, total = actions.find_patients(svc, intent.name_query, count=actions.MAX_CHOICES)
        if not found:
            return None, _reply(lang, t["none"].format(q=intent.name_query), "sad")
        if len(found) == 1:
            return found[0]["id"], None
        return None, _reply(
            lang,
            t["which"].format(n=total),
            "surprised",
            choices=[actions.patient_card(p) for p in found],
        )
    if body.context_patient_id:
        return body.context_patient_id, None
    return None, _reply(lang, t["need_patient"], "surprised")


def _patient_name(svc: FhirService, pid: str) -> tuple[str, dict[str, Any]]:
    p = svc.read("Patient", pid).resource
    return actions.display_name(p), actions.patient_card(p)


@router.get("/", include_in_schema=False)
def home() -> RedirectResponse:
    return RedirectResponse("/assistant")


def _static(name: str, media: str) -> Response:
    return Response(
        (STATIC / name).read_bytes(),
        media_type=media,
        headers={"Content-Security-Policy": CSP, "Cache-Control": "no-cache"},
    )


@router.get("/assistant", include_in_schema=False)
def page() -> Response:
    return _static("index.html", "text/html; charset=utf-8")


@router.get("/assistant/manual.md", include_in_schema=False)
def manual_md(request: Request, lang: str = "en") -> Response:
    doc = manual.build("pt" if lang == "pt" else "en", request.app.state.settings)
    return Response(
        doc["markdown"],
        media_type="text/markdown; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/assistant/sample.xml", include_in_schema=False)
def sample_document() -> Response:
    return _static("sample-cda.xml", "application/xml; charset=utf-8")


@router.get("/assistant/config", include_in_schema=False)
def config(request: Request) -> dict[str, bool]:
    st = request.app.state.settings
    return {
        "demo": st.auth_mode == "builtin" and st.enable_demo_auth,
        "model": knowledge.available(st),
    }


@router.get("/assistant/app.js", include_in_schema=False)
def script() -> Response:
    return _static("app.js", "text/javascript; charset=utf-8")


@router.get("/assistant/app.css", include_in_schema=False)
def style() -> Response:
    return _static("app.css", "text/css; charset=utf-8")


@router.post("/assistant/chat", tags=["Assistant"], summary="Ask the assistant to do something")
def chat(request: Request, who: Auth, body: ChatIn) -> dict[str, Any]:
    settings = request.app.state.settings
    lang = lang_of(body.message, body.lang or "en")
    t = TEXT[lang]
    intent = parse(body.message)
    no_patient = not (body.patient_id or body.context_patient_id or intent.name_query)
    if intent.name == "unknown" or (intent.name == "ask" and no_patient):
        planned = _plan_with_model(body.message, settings)
        intent = planned or intent
    if intent.name == "explain" or (intent.name == "ask" and no_patient):
        text = knowledge.answer(body.message, lang, settings)
        if text:
            return _reply(lang, text, "happy")
        if intent.name == "explain":
            return _reply(lang, t["no_explain"], "surprised")
    if intent.name == "unknown":
        return _reply(lang, t["unknown"], "sad")
    if intent.name == "help":
        return _reply(lang, t["help"], "happy")
    if intent.name == "integrate":
        doc = manual.build(lang, settings)
        return _reply(
            lang,
            t["manual"].format(url=f"{settings.base_url}/assistant/manual.md"),
            "happy",
            cards=[
                {
                    "type": "manual",
                    "title": doc["title"],
                    "sections": doc["sections"],
                    "markdown": doc["markdown"],
                }
            ],
        )
    if intent.name == "code":
        hits = actions.lookup_code(intent.code or "")
        if not hits:
            return _reply(lang, t["nocode"].format(code=intent.code), "sad")
        h = hits[0]
        return _reply(
            lang,
            t["code"].format(display=h["display"], system=h["system"]),
            "happy",
            cards=[{"type": "code", "hits": hits}],
        )
    key = settings.pseudonym_key.get_secret_value().encode()

    def run(svc: FhirService) -> dict[str, Any]:
        if intent.name == "count":
            return _reply(lang, t["count"].format(n=actions.count_patients(svc)), "happy")
        if intent.name == "search":
            found, total = actions.find_patients(svc, intent.name_query)
            if not found:
                return _reply(lang, t["none"].format(q=intent.name_query or ""), "sad")
            return _reply(
                lang,
                t["found"].format(n=total),
                "happy",
                cards=[{"type": "patients", "items": [actions.patient_card(p) for p in found]}],
            )
        pid, early = _resolve(svc, intent, body, t, lang)
        if early is not None or pid is None:
            return early or _reply(lang, t["need_patient"], "surprised")
        if intent.name == "deidentify":
            # a researcher may not read identities, so never look the name up for this action
            name, card = f"#{pid[:8]}", {"id": pid, "name": f"#{pid[:8]}"}
        else:
            name, card = _patient_name(svc, pid)
        base: dict[str, Any] = {"patient": card}
        if intent.name == "summary":
            cards = [actions.summary_card(svc, pid, settings.base_url)]
            return _reply(lang, t["summary"].format(name=name), "happy", cards=cards, **base)
        if intent.name == "everything":
            c = actions.everything_card(svc, pid)
            n = sum(c["counts"].values())
            return _reply(lang, t["everything"].format(name=name, n=n), "happy", cards=[c], **base)
        if intent.name == "deidentify":
            c = actions.deidentify_card(svc, pid, intent.mode, key)
            mode = MODE_PT[intent.mode] if lang == "pt" else intent.mode + "d"
            return _reply(
                lang,
                t["deid"].format(mode=mode, name=name, n=c["resources"]),
                "happy",
                cards=[c],
                **base,
            )
        # ask
        try:
            complete = providers.from_env()
        except providers.LLMNotConfigured:
            return _reply(lang, t["no_model"], "sad", **base)
        if not intent.question or len(intent.question.strip()) < 3:
            return _reply(lang, t["need_q"], "surprised", **base)
        c = actions.ask_card(svc, pid, intent.question, LLMGateway(complete, key))
        if c["type"] == "blocked":
            return _reply(lang, t["blocked"], "sad", cards=[c], **base)
        return _reply(lang, t["answer"], "happy", cards=[c], **base)

    try:
        return operate(request, who, "operation", "Patient", run)
    except FhirError as exc:
        if exc.status in (401, 429):
            raise
        why = exc.diagnostics
        return _reply(lang, t["forbidden"].format(why=why), "sad")
