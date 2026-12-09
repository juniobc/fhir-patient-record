"""Answers questions about the system itself, from the project's own documentation.

The model receives the user's sentence and this documentation (the README and the generated
integration manual). It never receives patient data: that path stays behind ``LLMGateway``.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import httpx

from fhir_ehr.assistant import manual
from fhir_ehr.config import Settings
from fhir_ehr.deid import providers

README = Path(__file__).parent / "knowledge" / "README.md"

INSTRUCTIONS = (
    "You are the built-in assistant of fhir-patient-record, an open-source FHIR R4 patient record "
    "server. Answer the user's question about this system accurately and concisely, using ONLY the "
    "documentation below. Reply in {language}. Use plain text, at most 8 sentences, no markdown "
    "headings. If the documentation does not say, say you do not know and point to the README. "
    "Never invent endpoints, settings or behaviour. You have no access to patient data in this "
    "conversation, so do not claim to have looked at any patient.\n"
)


@lru_cache(maxsize=1)
def _readme() -> str:
    text = README.read_text(encoding="utf-8")
    return re.sub(r"```mermaid.*?```", "", text, flags=re.S)  # diagrams are noise for a model


def prompt(question: str, lang: str, settings: Settings) -> str:
    doc = str(manual.build(lang, settings)["markdown"])
    language = "Brazilian Portuguese" if lang == "pt" else "English"
    return (
        INSTRUCTIONS.format(language=language)
        + "\n=== README ===\n"
        + _readme()
        + "\n=== INTEGRATION MANUAL OF THIS SERVER ===\n"
        + doc
        + "\n=== QUESTION ===\n"
        + question
    )


def available(settings: Settings) -> bool:
    """A model is configured, and it is either local or the operator allowed a hosted one."""
    try:
        providers.from_env()
    except providers.LLMNotConfigured:
        return False
    return providers.env_is_local() or settings.assistant_allow_remote_llm


def answer(question: str, lang: str, settings: Settings) -> str | None:
    if not available(settings):
        return None
    try:
        reply = providers.from_env()(prompt(question, lang, settings)).strip()
    except (httpx.HTTPError, ValueError):
        return None
    return reply or None
