"""Draft transaction Bundle builder shared by every ingestion path."""

from __future__ import annotations

import base64
import hashlib
import uuid
from typing import Any

TAG_SYSTEM = "https://github.com/juniobc/fhir-patient-record/ingest"
MAX_EMBED_BYTES = 1_000_000


class Draft:
    def __init__(self, origin: str) -> None:
        self.origin = origin  # e.g. "cda", "llm-extraction", "fhir-import"
        self.entries: list[dict[str, Any]] = []
        self.patient_ref: str | None = None

    def add(self, resource: dict[str, Any], *, if_none_exist: str | None = None) -> str:
        full = f"urn:uuid:{uuid.uuid4()}"
        meta = resource.setdefault("meta", {})
        meta.setdefault("tag", []).append({"system": TAG_SYSTEM, "code": self.origin})
        request: dict[str, Any] = {"method": "POST", "url": resource["resourceType"]}
        if if_none_exist:
            request["ifNoneExist"] = if_none_exist
        self.entries.append({"fullUrl": full, "resource": resource, "request": request})
        if resource["resourceType"] == "Patient" and self.patient_ref is None:
            self.patient_ref = full
        return full

    def source_document(
        self, data: bytes, *, filename: str | None, content_type: str, language: str | None
    ) -> None:
        """Keep the original document (small ones inline, always with its SHA-1) as a
        DocumentReference so every extracted fact can be traced back to its source."""
        attachment: dict[str, Any] = {
            "contentType": content_type,
            "size": len(data),
            "hash": base64.b64encode(hashlib.sha1(data).digest()).decode(),  # noqa: S324
        }
        if filename:
            attachment["title"] = filename[:200]
        if language:
            attachment["language"] = language
        if len(data) <= MAX_EMBED_BYTES:
            attachment["data"] = base64.b64encode(data).decode()
        doc: dict[str, Any] = {
            "resourceType": "DocumentReference",
            "status": "current",
            "docStatus": "preliminary",
            "type": {"text": "Source document of an automated import"},
            "content": [{"attachment": attachment}],
        }
        if self.patient_ref:
            doc["subject"] = {"reference": self.patient_ref}
        self.add(doc)

    def bundle(self) -> dict[str, Any]:
        return {"resourceType": "Bundle", "type": "transaction", "entry": self.entries}
