# ruff: noqa: RUF001
"""Understands a request (Portuguese or English) without any model.

Pure functions: easy to test and nothing leaves the process. An optional language model can
act as a fallback planner for phrasings the rules do not cover (see ``routes``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from fhir_ehr.fhir.util import fold

INTENTS = (
    "help",
    "integrate",
    "count",
    "search",
    "summary",
    "everything",
    "deidentify",
    "code",
    "ask",
    "explain",
)

_STOP_WORDS = (
    "a about achar ache an and anonimizar anonimize anonymise anonymize api are as at "
    "busca buscar busque chamada chamado com como completo conectar connect da das de "
    "deidentify desidentificar desidentifique display do dos e em encontrar encontre "
    "everything exiba favor find for full get give historico how in integracao integrar "
    "integrate integration inteira inteiro ips is linha list lista listar liste look "
    "lookup manual many me meu mim minha mostra mostrar mostre my na name named nas no "
    "nome nos o of on or os ou paciente pacientes para patient patients person pessoa "
    "please por pra procura procurar procure prontuario pseudonimizar pseudonimize "
    "pseudonymize qual quantas quantos que quem record resuma resumo search sem show "
    "sobre sumario summary tell tempo the timeline to total tudo um uma umas uns veja ver "
    "which who whole with "
)
_STOP = frozenset(_STOP_WORDS.split())


@dataclass
class Intent:
    name: str
    name_query: str | None = None
    code: str | None = None
    mode: str = "anonymize"
    question: str | None = None


def lang_of(message: str, default: str = "en") -> str:
    m = fold(message)
    pt = len(
        re.findall(
            r"\b(paciente|pacientes|resumo|quantos|buscar|procure|mostre|ajuda|tudo|"
            r"voce|voces|nao|sobre|qual|quem|desidentific\w*|anonimi\w*|historico|codigo|de|do|da|"
            r"como|quero|integro|integrar|integracao|conectar|com)\b",
            m,
        )
    )
    en = len(
        re.findall(
            r"\b(patient|patients|summary|how many|find|search|show|help|everything|"
            r"what|who|about|the|of|code|how|does|is|are|can|this|with|system|my|you|i|"
            r"integrate|list|connect)\b",
            m,
        )
    )
    if pt == en:
        return default
    return "pt" if pt > en else "en"


def name_from(message: str) -> str | None:
    tokens = re.findall(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", message, flags=re.UNICODE)
    kept = [t for t in tokens if fold(t) not in _STOP]
    return " ".join(kept[:4]) or None


_QUESTION_START = re.compile(
    r"^(what|how|why|which|where|when|does|do|can|could|is there|are there|tell me about|"
    r"o que|como|por ?que|qual|quais|onde|quando|existe|tem|voce suporta|explique|explain)\b"
)
_ABOUT_A_PERSON = re.compile(
    r"\b(he|she|him|her|his|hers|they|ele|ela|dele|dela|paciente|patient)\b"
)


def _is_open_question(m: str) -> bool:
    """A general question about the system: not a count, not about one patient."""
    if len(m.split()) < 3 or not _QUESTION_START.match(m):
        return False
    if re.search(r"\b(how many|quantos|quantas)\b", m):
        return False
    return not _ABOUT_A_PERSON.search(m)


def parse(message: str) -> Intent:
    raw = message.strip()
    m = fold(raw)
    if not m:
        return Intent("help")
    if re.search(r"\b(help|ajuda|ajudar|comandos|what can you do|o que (voce )?(faz|sabe))\b", m):
        return Intent("help")
    if re.search(
        r"\b(integr\w*|integrate|integration|manual|conectar|connect|how (do i|to) (use|connect)|"
        r"como (usar|uso|conecto)|documentacao|documentation)\b",
        m,
    ):
        return Intent("integrate")
    code = re.search(
        r"\b(?:code|codigo|cid|snomed|loinc|cvx|atc)\b\s*:?\s*([a-z0-9][a-z0-9.\-]*)", m
    )
    if code and any(c.isdigit() for c in code.group(1)):
        return Intent(
            "code", code=code.group(1).upper() if not code.group(1).isdigit() else code.group(1)
        )
    if _is_open_question(m):
        return Intent("explain", question=raw)
    if re.search(r"\b(ask|pergunt\w*|question)\b", m):
        q = re.sub(r"^\s*(ask|pergunt\w*|question)\s*:?\s*", "", raw, flags=re.I)
        return Intent("ask", question=q or raw)
    if re.search(r"anonimi|anonymi|desidentific|de-?identif|pseudonim|pseudonym", m):
        return Intent(
            "deidentify",
            name_query=name_from(raw),
            mode="pseudonymize" if ("pseudonim" in m or "pseudonym" in m) else "anonymize",
        )
    if re.search(r"\b(summary|resumo|resuma|ips|sumario)\b", m):
        return Intent("summary", name_query=name_from(raw))
    if re.search(r"\b(everything|tudo|historico|timeline|linha do tempo|completo)\b", m):
        return Intent("everything", name_query=name_from(raw))
    if re.search(r"\b(how many|quantos|quantas|total)\b", m):
        return Intent("count")
    if raw.endswith("?"):
        return Intent("ask", question=raw)
    if re.search(
        r"\b(find|search|look|list|show|busc\w*|procur\w*|ach\w*|encontr\w*|list\w*|mostr\w*|"
        r"patients?|pacientes?)\b",
        m,
    ):
        return Intent("search", name_query=name_from(raw))
    # a bare name is the most natural thing to type
    tokens = raw.split()
    if 1 <= len(tokens) <= 4 and all(t.replace("'", "").replace("-", "").isalpha() for t in tokens):
        return Intent("search", name_query=name_from(raw))
    return Intent("unknown")
