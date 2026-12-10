"""Model Context Protocol server for the FHIR API (read-only).

The server is a thin client of the REST API: every call carries the configured bearer token,
so scopes, role rules, Consent and audit are enforced by the FHIR server exactly as for any
other client. Nothing is cached and nothing is written.

Environment:
    FHIR_BASE_URL   base URL of the FHIR API (default http://localhost:8000)
    FHIR_TOKEN      bearer token the tools act with (required)
    FHIR_MCP_DEID_ONLY=1   expose only the de-identified tools (safe default for model use)
    FHIR_LLM_MODEL (+ FHIR_LLM_BASE_URL, FHIR_LLM_API_KEY)  enables ``ask_about_patient`` with a
        local (Ollama, llama.cpp, LM Studio, vLLM) or hosted OpenAI-compatible model; see
        :mod:`fhir_ehr.deid.providers`. The record is de-identified and leak-checked first.

Run:  ``fhir-ehr-mcp`` (stdio) or ``fhir-ehr-mcp --http`` (streamable HTTP).

Standalone converter (no FHIR server, no token): ``fhir-ehr-mcp --convert-only`` exposes
``convert_document`` (any document -> draft FHIR Bundle), ``check_brazilian_id`` and
``to_rnds_patient``. Add ``--allow-remote-model`` to let a hosted model read documents.
"""

from __future__ import annotations

import base64
import binascii
import os
import sys
from collections.abc import Callable
from typing import Any, Literal

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from fhir_ehr.deid import providers
from fhir_ehr.deid.llm_guard import LLMGateway, PrivacyViolation
from fhir_ehr.ips import label

MAX_RESULTS = 50


def _fail(resp: httpx.Response) -> ToolError:
    detail = resp.text[:300]
    try:
        issues = resp.json().get("issue", [])
        detail = "; ".join(i.get("diagnostics") or i.get("code", "") for i in issues) or detail
    except ValueError:
        pass
    return ToolError(f"FHIR server answered {resp.status_code}: {detail}")


def _compact(resource: dict[str, Any]) -> dict[str, Any]:
    return {
        "resourceType": resource.get("resourceType"),
        "id": resource.get("id"),
        "summary": label(resource),
    }


def build_server(
    client: httpx.Client,
    *,
    deid_only: bool = False,
    llm: Callable[[str], str] | None = None,
    pseudonym_key: bytes = b"",
) -> FastMCP:
    """Create the MCP server around an authenticated ``httpx.Client`` (injectable for tests)."""
    mcp = FastMCP(
        "fhir-patient-record",
        instructions=(
            "Read-only access to a FHIR R4 patient record. Data is limited by the caller's "
            "token. Prefer the de-identified tools when the output will be sent to a model."
        ),
    )

    def get(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = client.get(path, params=params)
        if resp.status_code >= 400:
            raise _fail(resp)
        body: dict[str, Any] = resp.json()
        return body

    def tool(fn: Any) -> Any:
        return mcp.tool()(fn)

    if not deid_only:

        @tool
        def search_resources(
            resource_type: str, query: str = "", count: int = 10, full: bool = False
        ) -> dict[str, Any]:
            """Search a resource type with a FHIR query string, e.g. resource_type="Patient",
            query="family=silva&birthdate=ge1980", or "Observation" with
            "patient=<id>&code=8867-4&_sort=-date". Returns compact results; set full=true
            for complete resources."""
            params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
            params["_count"] = str(min(max(count, 1), MAX_RESULTS))
            params.setdefault("_total", "accurate")
            bundle = get(f"/{resource_type}", params)
            found = [
                e["resource"]
                for e in bundle.get("entry", [])
                if e.get("search", {}).get("mode", "match") == "match"
            ]
            return {
                "total": bundle.get("total"),
                "returned": len(found),
                "results": found if full else [_compact(r) for r in found],
            }

        @tool
        def get_resource(resource_type: str, resource_id: str) -> dict[str, Any]:
            """Read one resource by type and id."""
            return get(f"/{resource_type}/{resource_id}")

        @tool
        def patient_summary(patient_id: str) -> dict[str, Any]:
            """International Patient Summary (IPS) document: problems, allergies, medications,
            immunizations, results, procedures."""
            return get(f"/Patient/{patient_id}/$summary")

        @tool
        def patient_everything(patient_id: str, count: int = 50) -> dict[str, Any]:
            """Compact list of everything in the patient's compartment."""
            bundle = get(
                f"/Patient/{patient_id}/$everything",
                {"_count": str(min(max(count, 1), 200))},
            )
            items = [_compact(e["resource"]) for e in bundle.get("entry", []) if "resource" in e]
            return {"total": bundle.get("total"), "returned": len(items), "items": items}

    if not deid_only:

        @tool
        def ingest_document(
            content_base64: str, filename: str = "", content_type: str = "text/plain"
        ) -> dict[str, Any]:
            """Read a document in any language (FHIR JSON/XML, CDA, HL7 v2, text or text-based
            PDF) into a DRAFT FHIR Bundle. Nothing is stored: a person reviews the draft and
            imports it through the REST API. Returns counts, warnings and the draft Bundle."""
            try:
                raw = base64.b64decode(content_base64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ToolError("content_base64 is not valid base64") from exc
            resp = client.post(
                "/$ingest",
                content=raw,
                headers={"Content-Type": content_type, "X-Filename": filename or ""},
            )
            if resp.status_code >= 400:
                raise _fail(resp)
            bundle = resp.json()
            kinds: dict[str, int] = {}
            for e in bundle.get("entry", []):
                t = e["resource"]["resourceType"]
                kinds[t] = kinds.get(t, 0) + 1
            return {
                "source": resp.headers.get("x-ingest-source"),
                "language": resp.headers.get("x-ingest-language"),
                "review": resp.headers.get("x-ingest-review"),
                "warnings": [
                    w for w in resp.headers.get("x-conversion-warnings", "").split(" | ") if w
                ],
                "resources": kinds,
                "draft_bundle": bundle,
            }

    @tool
    def deidentified_record(patient_id: str, mode: str = "anonymize") -> dict[str, Any]:
        """De-identified copy of a patient's record, safe to hand to a language model.
        mode: "anonymize" (year-only dates, no linkage) or "pseudonymize" (stable fake ids,
        shifted dates)."""
        if mode not in ("anonymize", "pseudonymize"):
            raise ToolError("mode must be 'anonymize' or 'pseudonymize'")
        return get(f"/Patient/{patient_id}/$deidentify", {"mode": mode})

    @tool
    def lookup_code(system: str, code: str) -> dict[str, Any]:
        """Look up a code (SNOMED CT, LOINC, ICD-10, ATC, CVX, UCUM) in the built-in
        terminology subset."""
        return get("/CodeSystem/$lookup", {"system": system, "code": code})

    if llm is not None:
        gateway = LLMGateway(llm, pseudonym_key or b"mcp-local-key")

        @tool
        def ask_about_patient(patient_id: str, question: str) -> str:
            """Ask the configured language model a question about one patient. The record is
            de-identified and checked for leaked identifiers before it leaves this process; do
            not put names, ids or dates of birth in the question."""
            docs: list[dict[str, Any]] = []
            path: str | None = f"/Patient/{patient_id}/$everything"
            params: dict[str, Any] | None = {"_count": "200"}
            while path and len(docs) < 5000:
                bundle = get(path, params)
                docs += [e["resource"] for e in bundle.get("entry", []) if "resource" in e]
                nxt = next(
                    (x["url"] for x in bundle.get("link", []) if x["relation"] == "next"), None
                )
                path, params = (httpx.URL(nxt).raw_path.decode(), None) if nxt else (None, None)
            try:
                return gateway.ask(question, docs, patient_id)
            except PrivacyViolation as exc:
                raise ToolError(f"Blocked before reaching the model: {exc}") from exc
            except StopIteration as exc:
                raise ToolError("Patient not found in the compartment") from exc
            except httpx.HTTPError as exc:
                raise ToolError(f"The model endpoint failed: {exc.__class__.__name__}") from exc

    return mcp


def add_local_tools(
    mcp: FastMCP,
    *,
    llm: Callable[[str], str] | None = None,
    vision: providers.Vision | None = None,
) -> None:
    """Tools that run inside this process and need no FHIR server: document conversion and
    Brazilian national identifiers (RNDS)."""
    from pathlib import Path

    from fhir_ehr.convert import summary
    from fhir_ehr.ingest import IngestError, ingest
    from fhir_ehr.mapping import rnds

    @mcp.tool()
    def convert_document(
        path: str = "", content_base64: str = "", filename: str = ""
    ) -> dict[str, Any]:
        """Convert ANY clinical document into a draft FHIR R4 transaction Bundle: FHIR JSON/XML,
        CDA, HL7 v2, PDF (text or scanned), Word, OpenDocument, RTF, HTML, e-mail (+ attachments),
        photos of documents, plain text - in any language. Give a local file ``path`` or the
        bytes as ``content_base64``. Machine-extracted facts are marked unconfirmed, codes are
        kept only if they exist in the built-in terminology, and the source is attached."""
        if path:
            p = Path(path).expanduser()
            if not p.is_file():
                raise ToolError(f"No such file: {path}")
            data, name = p.read_bytes(), filename or p.name
        elif content_base64:
            try:
                data = base64.b64decode(content_base64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ToolError("content_base64 is not valid base64") from exc
            name = filename
        else:
            raise ToolError("Give either path or content_base64")
        try:
            result = ingest(data, filename=name or None, llm=llm, vision=vision)
        except IngestError as exc:
            raise ToolError(str(exc)) from exc
        return {**summary(result), "bundle": result.bundle}

    @mcp.tool()
    def check_brazilian_id(value: str) -> dict[str, Any]:
        """Validate a Brazilian national identifier: CPF (11 digits) or CNS - Cartao Nacional de
        Saude (15 digits), by their check digits."""
        digits = "".join(c for c in value if c.isdigit())
        if len(digits) == 11:
            return {"type": "CPF", "valid": rnds.valid_cpf(digits), "system": rnds.RNDS_URIS["cpf"]}
        if len(digits) == 15:
            return {"type": "CNS", "valid": rnds.valid_cns(digits), "system": rnds.RNDS_URIS["cns"]}
        return {"type": None, "valid": False, "detail": "expected 11 (CPF) or 15 (CNS) digits"}

    @mcp.tool()
    def to_rnds_patient(patient: dict[str, Any], cpf: str = "", cns: str = "") -> dict[str, Any]:
        """Shape a FHIR Patient for Brazil's national health data network (RNDS): official CPF/CNS
        identifiers with their national systems and the RNDS profile."""
        try:
            return rnds.to_rnds_patient(patient, cpf=cpf or None, cns=cns or None)
        except rnds.RndsMappingError as exc:
            raise ToolError(str(exc)) from exc


def build_converter(
    *, llm: Callable[[str], str] | None = None, vision: providers.Vision | None = None
) -> FastMCP:
    """A standalone MCP server (no FHIR server, no token): convert documents into FHIR."""
    mcp = FastMCP(
        "fhir-convert",
        instructions=(
            "Converts clinical documents of any format and language into draft FHIR R4 Bundles. "
            "Results are drafts for human review; nothing is stored."
        ),
    )
    add_local_tools(mcp, llm=llm, vision=vision)
    return mcp


def _client_from_env() -> httpx.Client:
    token = os.environ.get("FHIR_TOKEN", "").strip()
    if not token:
        sys.exit("FHIR_TOKEN is required (a bearer token for the FHIR API)")
    return httpx.Client(
        base_url=os.environ.get("FHIR_BASE_URL", "http://localhost:8000").rstrip("/"),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/fhir+json"},
        timeout=30,
    )


def main() -> None:
    transport: Literal["stdio", "streamable-http"] = (
        "streamable-http" if "--http" in sys.argv else "stdio"
    )
    if "--convert-only" in sys.argv:
        from fhir_ehr.convert import models

        allow = "--allow-remote-model" in sys.argv
        conv_llm, conv_vision, _ = models(allow)
        build_converter(llm=conv_llm, vision=conv_vision).run(transport=transport)
        return
    deid_only = os.environ.get("FHIR_MCP_DEID_ONLY", "").lower() in ("1", "true", "yes")
    llm = providers.from_env() if os.environ.get("FHIR_LLM_MODEL") else None
    server = build_server(
        _client_from_env(),
        deid_only=deid_only,
        llm=llm,
        pseudonym_key=os.environ.get("FHIR_MCP_DEID_KEY", "").encode(),
    )
    server.run(transport=transport)


if __name__ == "__main__":
    main()
