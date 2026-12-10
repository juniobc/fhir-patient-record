"""``fhir-ehr convert``: any clinical document on disk -> a FHIR R4 transaction Bundle.

No server and no database: the same ingestion pipeline as ``POST /$ingest``, run in-process.
Structured formats (FHIR, CDA, HL7 v2) need nothing else; free text, PDFs, Word/OpenDocument,
RTF, HTML and e-mail need a language model, and scans/photos a model that reads images
(``FHIR_LLM_*``, local or hosted). The document is identifiable, so a hosted model is used only
with ``--allow-remote-model`` (or ``EHR_INGEST_ALLOW_REMOTE_LLM=true``).
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fhir_ehr.deid import providers
from fhir_ehr.ingest import IngestError, IngestResult, ingest
from fhir_ehr.ingest.pipeline import Vision


def models(allow_remote: bool) -> tuple[Callable[[str], str] | None, Vision | None, str]:
    """The configured model endpoints, or ``None`` when absent or not allowed (with a note)."""
    try:
        llm = providers.from_env()
    except providers.LLMNotConfigured:
        return None, None, "no model configured: structured formats only"
    vision: Vision | None = None
    with contextlib.suppress(providers.LLMNotConfigured):
        vision = providers.vision_from_env()
    if providers.env_is_local():
        return llm, vision, "local model"
    flag = os.environ.get("EHR_INGEST_ALLOW_REMOTE_LLM", "").lower() in ("1", "true", "yes")
    if allow_remote or flag:
        return llm, vision, "hosted model (allowed)"
    return None, None, "hosted model configured but not allowed (--allow-remote-model)"


def summary(result: IngestResult) -> dict[str, Any]:
    kinds = Counter(e["resource"]["resourceType"] for e in result.bundle.get("entry", []))
    return {
        "source": result.kind,
        "language": result.language,
        "review": "required" if result.machine_extracted else "recommended",
        "resources": dict(kinds),
        "warnings": result.warnings,
    }


def convert_file(
    path: Path,
    llm: Callable[[str], str] | None,
    vision: Vision | None,
) -> IngestResult:
    return ingest(path.read_bytes(), filename=path.name, llm=llm, vision=vision)


def run(files: list[str], out: str | None, allow_remote: bool, quiet: bool = False) -> int:
    paths: list[Path] = []
    for f in files:
        p = Path(f)
        if p.is_dir():
            paths += sorted(x for x in p.iterdir() if x.is_file())
        else:
            paths.append(p)
    if not paths:
        print("fhir-ehr convert: no input files", file=sys.stderr)
        return 2
    llm, vision, note = models(allow_remote)
    if not quiet:
        print(f"fhir-ehr convert: {note}", file=sys.stderr)
    many = len(paths) > 1
    target = Path(out) if out else None
    if many and target is None:
        print("fhir-ehr convert: several inputs need -o DIRECTORY", file=sys.stderr)
        return 2
    if many and target is not None:
        target.mkdir(parents=True, exist_ok=True)
    failures = 0
    for p in paths:
        try:
            result = convert_file(p, llm, vision)
        except (IngestError, OSError) as exc:
            failures += 1
            print(f"{p.name}: FAILED - {exc}", file=sys.stderr)
            continue
        text = json.dumps(result.bundle, indent=2, ensure_ascii=False)
        if target is None:
            sys.stdout.write(text + "\n")
        else:
            dest = target / f"{p.stem}.fhir.json" if many else target
            dest.write_text(text, encoding="utf-8")
        if not quiet:
            s = summary(result)
            res = ", ".join(f"{n} {t}" for t, n in s["resources"].items())
            lang = f", {s['language']}" if s["language"] else ""
            print(f"{p.name}: {s['source']}{lang} -> {res}", file=sys.stderr)
            for w in s["warnings"][:5]:
                print(f"  ! {w}", file=sys.stderr)
    return 1 if failures else 0
