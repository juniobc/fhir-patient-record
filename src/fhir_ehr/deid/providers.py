"""Model endpoint configuration: local or cloud, chosen by the operator.

Providers (``FHIR_LLM_PROVIDER``):

* ``openai-compatible`` (default): any OpenAI-style ``/chat/completions`` server. Ollama, llama.cpp
  server, LM Studio and vLLM run locally and nothing leaves the machine; ``openai`` is the same
  protocol against api.openai.com.
* ``anthropic``: the Anthropic Messages API.
* ``gemini``: the Google Gemini ``generateContent`` API.

Hosted providers receive only the de-identified, leak-checked text built by
:class:`fhir_ehr.deid.llm_guard.LLMGateway`; the operator remains responsible for the
provider's data-processing terms. No vendor SDK is needed (plain HTTPS).

    FHIR_LLM_PROVIDER   openai-compatible | openai | anthropic | gemini
    FHIR_LLM_MODEL      required, e.g. llama3.1:8b, gpt-4o-mini, a Claude or Gemini model id
    FHIR_LLM_BASE_URL   default depends on the provider (Ollama locally)
    FHIR_LLM_API_KEY    required for hosted providers, optional for local servers
    FHIR_LLM_TIMEOUT    seconds, default 120
"""

from __future__ import annotations

import base64
import os
from collections.abc import Callable, Mapping

import httpx

DEFAULT_BASE_URL = "http://localhost:11434/v1"


class LLMNotConfigured(RuntimeError):
    pass


def openai_compatible(
    base_url: str,
    model: str,
    api_key: str | None = None,
    *,
    timeout: float = 120,
    client: httpx.Client | None = None,
) -> Callable[[str], str]:
    http = client or httpx.Client(timeout=timeout)
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    def complete(prompt: str) -> str:
        resp = http.post(
            url,
            headers=headers,
            json={"model": model, "messages": [{"role": "user", "content": prompt}]},
        )
        resp.raise_for_status()
        return str(resp.json()["choices"][0]["message"]["content"])

    return complete


def anthropic(
    model: str,
    api_key: str,
    *,
    base_url: str = "https://api.anthropic.com",
    max_tokens: int = 4096,
    timeout: float = 120,
    client: httpx.Client | None = None,
) -> Callable[[str], str]:
    http = client or httpx.Client(timeout=timeout)
    url = base_url.rstrip("/") + "/v1/messages"
    headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}

    def complete(prompt: str) -> str:
        resp = http.post(
            url,
            headers=headers,
            json={
                "model": model,
                "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": prompt}],
            },
        )
        resp.raise_for_status()
        return "".join(b.get("text", "") for b in resp.json()["content"])

    return complete


def gemini(
    model: str,
    api_key: str,
    *,
    base_url: str = "https://generativelanguage.googleapis.com/v1beta",
    timeout: float = 120,
    client: httpx.Client | None = None,
) -> Callable[[str], str]:
    http = client or httpx.Client(timeout=timeout)
    url = f"{base_url.rstrip('/')}/models/{model}:generateContent"
    headers = {"x-goog-api-key": api_key}

    def complete(prompt: str) -> str:
        resp = http.post(url, headers=headers, json={"contents": [{"parts": [{"text": prompt}]}]})
        resp.raise_for_status()
        parts = resp.json()["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts)

    return complete


Vision = Callable[[str, bytes, str], str]
"""``see(prompt, image_bytes, mime_type) -> text``: one image plus an instruction."""


def openai_compatible_vision(
    base_url: str, model: str, api_key: str | None = None, *, timeout: float = 180
) -> Vision:
    http = httpx.Client(timeout=timeout)
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    def see(prompt: str, image: bytes, mime: str) -> str:
        data_url = f"data:{mime};base64,{base64.b64encode(image).decode()}"
        content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": data_url}},
        ]
        resp = http.post(
            url,
            headers=headers,
            json={"model": model, "messages": [{"role": "user", "content": content}]},
        )
        resp.raise_for_status()
        return str(resp.json()["choices"][0]["message"]["content"])

    return see


def anthropic_vision(
    model: str,
    api_key: str,
    *,
    base_url: str = "https://api.anthropic.com",
    timeout: float = 180,
) -> Vision:
    http = httpx.Client(timeout=timeout)
    url = base_url.rstrip("/") + "/v1/messages"
    headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}

    def see(prompt: str, image: bytes, mime: str) -> str:
        source = {"type": "base64", "media_type": mime, "data": base64.b64encode(image).decode()}
        content = [{"type": "image", "source": source}, {"type": "text", "text": prompt}]
        resp = http.post(
            url,
            headers=headers,
            json={
                "model": model,
                "max_tokens": 4096,
                "messages": [{"role": "user", "content": content}],
            },
        )
        resp.raise_for_status()
        return "".join(b.get("text", "") for b in resp.json()["content"])

    return see


def gemini_vision(
    model: str,
    api_key: str,
    *,
    base_url: str = "https://generativelanguage.googleapis.com/v1beta",
    timeout: float = 180,
) -> Vision:
    http = httpx.Client(timeout=timeout)
    url = f"{base_url.rstrip('/')}/models/{model}:generateContent"
    headers = {"x-goog-api-key": api_key}

    def see(prompt: str, image: bytes, mime: str) -> str:
        inline = {"mime_type": mime, "data": base64.b64encode(image).decode()}
        body = {"contents": [{"parts": [{"inline_data": inline}, {"text": prompt}]}]}
        resp = http.post(url, headers=headers, json=body)
        resp.raise_for_status()
        parts = resp.json()["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts)

    return see


def vision_from_env(env: Mapping[str, str] | None = None) -> Vision:
    """The same endpoint as :func:`from_env`, used with images (scans, photos of documents).

    ``FHIR_LLM_VISION_MODEL`` overrides the model when the text model cannot read images."""
    e = os.environ if env is None else env
    model = (e.get("FHIR_LLM_VISION_MODEL") or e.get("FHIR_LLM_MODEL", "")).strip()
    if not model:
        raise LLMNotConfigured("Set FHIR_LLM_MODEL (or FHIR_LLM_VISION_MODEL) to read images")
    provider = e.get("FHIR_LLM_PROVIDER", "openai-compatible").strip().lower()
    key = e.get("FHIR_LLM_API_KEY") or None
    base = e.get("FHIR_LLM_BASE_URL") or None
    timeout = float(e.get("FHIR_LLM_TIMEOUT", "180"))
    if provider in ("openai-compatible", "openai"):
        default = "https://api.openai.com/v1" if provider == "openai" else DEFAULT_BASE_URL
        return openai_compatible_vision(base or default, model, key, timeout=timeout)
    if not key:
        raise LLMNotConfigured(f"FHIR_LLM_API_KEY is required for {provider}")
    if provider == "anthropic":
        return anthropic_vision(
            model, key, base_url=base or "https://api.anthropic.com", timeout=timeout
        )
    if provider == "gemini":
        return gemini_vision(
            model,
            key,
            base_url=base or "https://generativelanguage.googleapis.com/v1beta",
            timeout=timeout,
        )
    raise LLMNotConfigured(f"Unknown FHIR_LLM_PROVIDER {provider!r}")


def is_local(base_url: str) -> bool:
    host = httpx.URL(base_url).host
    return host in ("localhost", "127.0.0.1", "::1", "host.docker.internal") or host.endswith(
        ".localhost"
    )


def from_env(env: Mapping[str, str] | None = None) -> Callable[[str], str]:
    e = os.environ if env is None else env
    model = e.get("FHIR_LLM_MODEL", "").strip()
    if not model:
        raise LLMNotConfigured("Set FHIR_LLM_MODEL (and FHIR_LLM_PROVIDER, FHIR_LLM_API_KEY)")
    provider = e.get("FHIR_LLM_PROVIDER", "openai-compatible").strip().lower()
    key = e.get("FHIR_LLM_API_KEY") or None
    base = e.get("FHIR_LLM_BASE_URL") or None
    timeout = float(e.get("FHIR_LLM_TIMEOUT", "120"))
    if provider in ("openai-compatible", "openai"):
        default = "https://api.openai.com/v1" if provider == "openai" else DEFAULT_BASE_URL
        if provider == "openai" and not key:
            raise LLMNotConfigured("FHIR_LLM_API_KEY is required for openai")
        return openai_compatible(base or default, model, key, timeout=timeout)
    if provider in ("anthropic", "gemini"):
        if not key:
            raise LLMNotConfigured(f"FHIR_LLM_API_KEY is required for {provider}")
        if provider == "anthropic":
            return anthropic(
                model, key, base_url=base or "https://api.anthropic.com", timeout=timeout
            )
        return gemini(
            model,
            key,
            base_url=base or "https://generativelanguage.googleapis.com/v1beta",
            timeout=timeout,
        )
    raise LLMNotConfigured(f"Unknown FHIR_LLM_PROVIDER {provider!r}")


def env_is_local(env: Mapping[str, str] | None = None) -> bool:
    """True when the configured model runs on this machine / network-local (no cloud vendor)."""
    e = os.environ if env is None else env
    provider = e.get("FHIR_LLM_PROVIDER", "openai-compatible").strip().lower()
    if provider != "openai-compatible":
        return False
    return is_local(e.get("FHIR_LLM_BASE_URL") or DEFAULT_BASE_URL)
