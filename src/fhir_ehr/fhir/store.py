"""The resource store: versioned CRUD, conditional operations, history, integrity."""

from __future__ import annotations

import copy
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from fhir_ehr.config import Settings
from fhir_ehr.db import HistoryRow, ResourceRow, SearchIndexRow
from fhir_ehr.fhir import resources as R
from fhir_ehr.fhir import searchparams, validation
from fhir_ehr.fhir.errors import FhirError, gone, invalid, not_found
from fhir_ehr.fhir.search import SearchEngine, split_values
from fhir_ehr.fhir.util import ID_RE, fhir_instant, split_reference, utcnow, walk_references

_ETAG_RE = re.compile(r'^(?:W/)?"?([^"]+)"?$')


@dataclass
class Stored:
    resource: dict[str, Any]
    version_id: int
    last_updated: datetime
    created: bool = False
    unchanged: bool = False
    warnings: list[dict[str, Any]] | None = None

    @property
    def etag(self) -> str:
        return f'W/"{self.version_id}"'


def parse_etag(value: str | None) -> int | None:
    if not value:
        return None
    m = _ETAG_RE.match(value.strip())
    if not m:
        raise invalid(f"Malformed ETag/If-Match value {value!r}")
    try:
        return int(m.group(1))
    except ValueError as exc:
        raise invalid(f"Malformed ETag/If-Match value {value!r}") from exc


def _strip_meta(resource: dict[str, Any]) -> dict[str, Any]:
    r = copy.deepcopy(resource)
    meta = r.get("meta", {})
    for k in ("versionId", "lastUpdated"):
        meta.pop(k, None)
    if meta:
        r["meta"] = meta
    else:
        r.pop("meta", None)
    return r


class Store:
    def __init__(self, session: Session, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self._deferred: list[tuple[str, str, set[tuple[str, str]]]] = []
        self.defer_integrity = False

    # ------------------------------------------------------------------ helpers
    def _row(self, rtype: str, rid: str, *, lock: bool = False) -> ResourceRow | None:
        stmt = select(ResourceRow).where(ResourceRow.resource_type == rtype, ResourceRow.id == rid)
        if lock:
            # populate_existing: after waiting for the lock, refresh a row the session already
            # loaded, otherwise the loser of a race compares If-Match against stale state
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return self.session.scalars(stmt).first()

    def _patient_id(self, rtype: str, rid: str, resource: dict[str, Any]) -> str | None:
        if rtype == "Patient":
            return rid
        if rtype in R.PATIENT_PATHS:
            for path in R.PATIENT_PATHS[rtype]:
                node = resource.get(path)
                nodes = node if isinstance(node, list) else [node]
                for n in nodes:
                    sr = (
                        split_reference(n["reference"])
                        if isinstance(n, dict) and isinstance(n.get("reference"), str)
                        else None
                    )
                    if sr and sr[0] == "Patient":
                        return sr[1]
            return None
        if rtype in ("Provenance", "AuditEvent"):
            refs: list[str] = []
            if rtype == "Provenance":
                refs = [t.get("reference", "") for t in resource.get("target", [])]
            else:
                refs = [e.get("what", {}).get("reference", "") for e in resource.get("entity", [])]
            for ref in refs:
                sr = split_reference(ref)
                if not sr:
                    continue
                if sr[0] == "Patient":
                    return sr[1]
                target = self._row(*sr)
                if target is not None and target.patient_id:
                    return target.patient_id
        return None

    def _refs(self, resource: dict[str, Any]) -> set[tuple[str, str]]:
        found: set[tuple[str, str]] = set()
        for container, key in walk_references(resource):
            ref = container[key]
            if ref.startswith(("#", "urn:")) or "?" in ref:
                continue
            if ref.startswith(("http://", "https://")) and not ref.startswith(
                self.settings.base_url
            ):
                continue
            sr = split_reference(ref)
            if sr and sr[0] in R.SUPPORTED_TYPES:
                found.add(sr)
        return found

    def _check_refs(self, owner: str, refs: set[tuple[str, str]]) -> None:
        if not self.settings.enforce_referential_integrity or not refs:
            return
        missing = []
        for t, i in sorted(refs):
            row = self._row(t, i)
            if row is None or row.deleted:
                missing.append(f"{t}/{i}")
        if missing:
            raise FhirError(
                422,
                "processing",
                f"{owner} references resource(s) that do not exist: {', '.join(missing)}",
                expression=[owner],
            )

    def flush_integrity(self) -> None:
        """Verify references collected while ``defer_integrity`` was on (transactions)."""
        pending, self._deferred = self._deferred, []
        self.session.flush()
        for owner, _rid, refs in pending:
            self._check_refs(owner, refs)

    def _reindex(self, rtype: str, rid: str, resource: dict[str, Any] | None) -> None:
        self.session.execute(
            delete(SearchIndexRow).where(
                SearchIndexRow.resource_type == rtype, SearchIndexRow.resource_id == rid
            )
        )
        if resource is None:
            return
        rows = []
        for e in searchparams.extract(rtype, resource):
            rows.append(
                SearchIndexRow(
                    resource_type=rtype,
                    resource_id=rid,
                    param=e.param,
                    system=e.system,
                    code=e.code,
                    text=e.text,
                    text_norm=searchparams.normalise_text(e.text) if e.text else None,
                    date_low=e.date_low,
                    date_high=e.date_high,
                    num=e.num,
                    ref_type=e.ref_type,
                    ref_id=e.ref_id,
                )
            )
        self.session.add_all(rows)

    def _save(
        self,
        rtype: str,
        rid: str,
        resource: dict[str, Any],
        *,
        method: str,
        existing: ResourceRow | None,
    ) -> Stored:
        now = utcnow()
        version = (existing.version_id + 1) if existing else 1
        doc = copy.deepcopy(resource)
        doc["id"] = rid
        meta = doc.setdefault("meta", {})
        meta["versionId"] = str(version)
        meta["lastUpdated"] = fhir_instant(now)
        patient_id = self._patient_id(rtype, rid, doc)
        if existing is None:
            self.session.add(
                ResourceRow(
                    resource_type=rtype,
                    id=rid,
                    version_id=version,
                    last_updated=now,
                    deleted=False,
                    patient_id=patient_id,
                    data=doc,
                )
            )
        else:
            existing.version_id = version
            existing.last_updated = now
            existing.deleted = False
            existing.patient_id = patient_id
            existing.data = doc
        self.session.add(
            HistoryRow(
                resource_type=rtype,
                id=rid,
                version_id=version,
                method=method,
                last_updated=now,
                data=doc,
            )
        )
        try:
            self.session.flush()
        except IntegrityError as exc:
            raise FhirError(409, "conflict", "Concurrent update detected; retry") from exc
        self._reindex(rtype, rid, doc)
        return Stored(doc, version, now)

    def _validate(self, resource: dict[str, Any]) -> list[dict[str, Any]]:
        return validation.ensure_valid(resource)

    def _check_type(self, rtype: str) -> None:
        if rtype not in R.SUPPORTED_TYPES:
            raise FhirError(404, "not-supported", f"Resource type {rtype} is not supported")

    # --------------------------------------------------------------- operations
    def create(self, resource: dict[str, Any], *, if_none_exist: str | None = None) -> Stored:
        rtype = resource.get("resourceType")
        if not isinstance(rtype, str):
            raise invalid("resourceType is required", ["resourceType"])
        self._check_type(rtype)
        if if_none_exist:
            matches = self.find_ids(rtype, if_none_exist)
            if len(matches) == 1:
                s = self.read(rtype, matches[0])
                s.created = False
                return s
            if len(matches) > 1:
                raise FhirError(
                    412, "multiple-matches", f"Conditional create matched {len(matches)} resources"
                )
        warnings = self._validate(resource)
        rid = str(uuid.uuid4())
        refs = self._refs(resource)
        if self.defer_integrity:
            self._deferred.append((rtype, rid, refs))
        else:
            self._check_refs(rtype, refs)
        stored = self._save(rtype, rid, resource, method="POST", existing=None)
        stored.created = True
        stored.warnings = [w for w in warnings if w["severity"] != "error"]
        return stored

    def create_system(self, resource: dict[str, Any]) -> Stored:
        """Server-generated resources (AuditEvent, Provenance): validated, no integrity check."""
        rtype = resource["resourceType"]
        self._validate(resource)
        return self._save(rtype, str(uuid.uuid4()), resource, method="POST", existing=None)

    def patient_id_of(self, rtype: str, rid: str, resource: dict[str, Any]) -> str | None:
        return self._patient_id(rtype, rid, resource)

    def update(
        self, rtype: str, rid: str, resource: dict[str, Any], *, if_match: str | None = None
    ) -> Stored:
        self._check_type(rtype)
        if resource.get("resourceType") != rtype:
            raise invalid(f"Body resourceType must be {rtype}", ["resourceType"])
        if "id" in resource and resource["id"] != rid:
            raise invalid("Resource id in body does not match the URL", [f"{rtype}.id"])
        if not ID_RE.match(rid):
            raise invalid(f"Invalid id '{rid}'")
        existing = self._row(rtype, rid, lock=True)
        expected = parse_etag(if_match)
        if existing is not None and not existing.deleted:
            if expected is None and self.settings.require_if_match:
                raise FhirError(428, "processing", "If-Match header is required for updates")
            if expected is not None and expected != existing.version_id:
                raise FhirError(
                    412,
                    "conflict",
                    f"Version mismatch: current is {existing.version_id}, If-Match was {expected}",
                )
        elif expected is not None and existing is not None:
            raise FhirError(412, "conflict", "Resource is deleted")
        if existing is None and not self.settings.allow_update_as_create:
            raise not_found(rtype, rid)
        warnings = self._validate(resource)
        if (
            existing is not None
            and not existing.deleted
            and existing.data is not None
            and _strip_meta(existing.data) == _strip_meta({**resource, "id": rid})
        ):
            s = Stored(existing.data, existing.version_id, existing.last_updated, unchanged=True)
            s.warnings = [w for w in warnings if w["severity"] != "error"]
            return s
        refs = self._refs(resource)
        if self.defer_integrity:
            self._deferred.append((rtype, rid, refs))
        else:
            self._check_refs(rtype, refs)
        was_alive = existing is not None and not existing.deleted
        stored = self._save(rtype, rid, resource, method="PUT", existing=existing)
        stored.created = not was_alive
        stored.warnings = [w for w in warnings if w["severity"] != "error"]
        return stored

    def read(self, rtype: str, rid: str) -> Stored:
        self._check_type(rtype)
        row = self._row(rtype, rid)
        if row is None:
            raise not_found(rtype, rid)
        if row.deleted or row.data is None:
            raise gone(rtype, rid)
        return Stored(row.data, row.version_id, row.last_updated)

    def vread(self, rtype: str, rid: str, version: int) -> Stored:
        self._check_type(rtype)
        h = self.session.get(HistoryRow, (rtype, rid, version))
        if h is None:
            raise not_found(rtype, f"{rid}/_history/{version}")
        if h.data is None:
            raise gone(rtype, rid)
        return Stored(h.data, h.version_id, h.last_updated)

    def delete(self, rtype: str, rid: str, *, if_match: str | None = None) -> int | None:
        """Soft-delete. Returns the new version id, or ``None`` if nothing was there."""
        self._check_type(rtype)
        existing = self._row(rtype, rid, lock=True)
        if existing is None or existing.deleted:
            return None
        expected = parse_etag(if_match)
        if expected is not None and expected != existing.version_id:
            raise FhirError(412, "conflict", "Version mismatch on delete")
        if self.settings.enforce_referential_integrity:
            self.session.flush()
            referrers = self.session.execute(
                select(SearchIndexRow.resource_type, SearchIndexRow.resource_id)
                .join(
                    ResourceRow,
                    (ResourceRow.resource_type == SearchIndexRow.resource_type)
                    & (ResourceRow.id == SearchIndexRow.resource_id),
                )
                .where(
                    SearchIndexRow.ref_type == rtype,
                    SearchIndexRow.ref_id == rid,
                    ResourceRow.deleted.is_(False),
                    ~(
                        (SearchIndexRow.resource_type == rtype)
                        & (SearchIndexRow.resource_id == rid)
                    ),
                )
                .distinct()
                .limit(5)
            ).all()
            referrers = [r for r in referrers if r[0] not in ("Provenance", "AuditEvent")]
            if referrers:
                names = ", ".join(f"{t}/{i}" for t, i in referrers)
                raise FhirError(409, "conflict", f"{rtype}/{rid} is still referenced by: {names}")
        now = utcnow()
        existing.version_id += 1
        existing.last_updated = now
        existing.deleted = True
        existing.data = None
        self.session.add(
            HistoryRow(
                resource_type=rtype,
                id=rid,
                version_id=existing.version_id,
                method="DELETE",
                last_updated=now,
                data=None,
            )
        )
        self.session.flush()
        self._reindex(rtype, rid, None)
        return existing.version_id

    # ------------------------------------------------------------ conditional
    def find_ids(self, rtype: str, query: str) -> list[str]:
        from urllib.parse import parse_qsl

        pairs = parse_qsl(query.lstrip("?"), keep_blank_values=True)
        if not pairs:
            raise invalid("Conditional operations need at least one search parameter")
        Rr = ResourceRow
        conds = SearchEngine().where(rtype, pairs, Rr)
        return list(self.session.scalars(select(Rr.id).where(*conds).limit(2)))

    def update_conditional(self, rtype: str, query: str, resource: dict[str, Any]) -> Stored:
        ids = self.find_ids(rtype, query)
        if len(ids) > 1:
            raise FhirError(412, "multiple-matches", "Conditional update matched several resources")
        if ids:
            return self.update(rtype, ids[0], {**resource, "id": ids[0]})
        if resource.get("id"):
            return self.update(rtype, str(resource["id"]), resource)
        return self.create(resource)

    def delete_conditional(self, rtype: str, query: str) -> int:
        ids = self.find_ids(rtype, query)
        if len(ids) > 1:
            raise FhirError(412, "multiple-matches", "Conditional delete matched several resources")
        for i in ids:
            self.delete(rtype, i)
        return len(ids)

    # ---------------------------------------------------------------- history
    def history(
        self,
        rtype: str | None,
        rid: str | None,
        *,
        since: datetime | None,
        count: int,
        offset: int,
        extra: list[Any] | None = None,
    ) -> tuple[list[HistoryRow], int]:
        """Versions newest-first. ``extra`` are conditions on the *current* ResourceRow."""
        H = HistoryRow
        conds: list[Any] = list(extra or [])
        if rtype:
            self._check_type(rtype)
            conds.append(H.resource_type == rtype)
        if rid:
            conds.append(H.id == rid)
            if self._row(rtype or "", rid) is None:
                raise not_found(rtype or "", rid)
        if since:
            conds.append(H.last_updated >= since)
        join = (H.resource_type == ResourceRow.resource_type) & (H.id == ResourceRow.id)
        total = (
            self.session.scalar(
                select(func.count()).select_from(H).join(ResourceRow, join).where(*conds)
            )
            or 0
        )
        rows = list(
            self.session.scalars(
                select(H)
                .join(ResourceRow, join)
                .where(*conds)
                .order_by(H.last_updated.desc(), H.version_id.desc())
                .limit(count)
                .offset(offset)
            )
        )
        return rows, total

    # -------------------------------------------------------------- compartment
    def compartment(
        self,
        patient_id: str,
        *,
        types: list[str] | None = None,
        since: datetime | None = None,
        count: int = 100,
        offset: int = 0,
    ) -> tuple[list[ResourceRow], int]:
        Rr = ResourceRow
        conds = [Rr.patient_id == patient_id, Rr.deleted.is_(False)]
        if types:
            conds.append(Rr.resource_type.in_(types))
        if since:
            conds.append(Rr.last_updated >= since)
        conds.append(Rr.resource_type != "AuditEvent")
        total = self.session.scalar(select(func.count()).select_from(Rr).where(*conds)) or 0
        rows = list(
            self.session.scalars(
                select(Rr)
                .where(*conds)
                .order_by((Rr.resource_type != "Patient"), Rr.resource_type, Rr.id)
                .limit(count)
                .offset(offset)
            )
        )
        return rows, total

    def linked(self, rows: list[ResourceRow]) -> list[ResourceRow]:
        """Practitioner/Organization resources referenced by ``rows`` (one hop)."""
        keys: set[tuple[str, str]] = set()
        have = {(r.resource_type, r.id) for r in rows}
        for r in rows:
            if r.data:
                keys |= {k for k in self._refs(r.data) if k[0] in R.NON_PATIENT_TYPES}
        keys -= have
        out = []
        for t, i in sorted(keys):
            row = self._row(t, i)
            if row and not row.deleted:
                out.append(row)
        return out


__all__ = ["Store", "Stored", "parse_etag", "split_values"]
