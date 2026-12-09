"""Search engine: FHIR search parameters -> SQL over the search index.

Supported: token / string / date / reference / quantity / number parameters with their
prefixes and the modifiers ``:exact :contains :not :missing :text :<Type>``; comma (OR) and
repeated-parameter (AND) semantics; one-level and multi-level forward chaining
(``subject:Patient.name=``); reverse chaining (``_has``); ``_id``, ``_lastUpdated``,
``_sort``, ``_count``/``_offset`` paging, ``_include``/``_revinclude`` (+ ``:iterate``),
``_summary=count``, ``_total``, ``_elements``.

Not supported (documented in the README): composite parameters, ``:above/:below/:in``
terminology modifiers, ``:of-type``, special ``near`` parameters.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, cast

from sqlalchemy import ColumnElement, and_, exists, func, not_, or_, select, tuple_
from sqlalchemy.orm import Session, aliased

from fhir_ehr.db import ResourceRow, SearchIndexRow
from fhir_ehr.fhir.errors import FhirError, invalid
from fhir_ehr.fhir.searchparams import COMMON_PARAMS, Param, date_range, params_for
from fhir_ehr.fhir.util import fold, split_reference

SI = SearchIndexRow
PREFIXES = ("eq", "ne", "gt", "lt", "ge", "le", "sa", "eb", "ap")
CONTROL = {
    "_count",
    "_offset",
    "_sort",
    "_include",
    "_revinclude",
    "_summary",
    "_total",
    "_elements",
    "_format",
    "_pretty",
    "_type",
    "_since",
    "_at",
}
Restrict = Callable[[str, Any], list[ColumnElement[bool]]]


def split_values(raw: str) -> list[str]:
    """Split a parameter value on unescaped commas (``\\,`` is a literal comma)."""
    parts = re.split(r"(?<!\\),", raw)
    return [p.replace("\\,", ",").replace("\\$", "$").replace("\\|", "|") for p in parts]


def _prefix(value: str) -> tuple[str, str]:
    if len(value) > 2 and value[:2] in PREFIXES and (value[2].isdigit() or value[2] in "+-."):
        return value[:2], value[2:]
    return "eq", value


# ---------------------------------------------------------------- per-type conditions


def _date_cond(prefix: str, low_col: Any, high_col: Any, value: str) -> ColumnElement[bool]:
    try:
        p_low, p_high = date_range(value)
    except (ValueError, OverflowError) as exc:
        raise invalid(f"Invalid date value '{value}'") from exc
    eq = and_(low_col >= p_low, high_col <= p_high)
    result: dict[str, ColumnElement[bool]] = {
        "eq": eq,
        "ne": not_(eq),
        "gt": high_col > p_high,
        "lt": low_col < p_low,
        "ge": or_(high_col > p_high, eq),
        "le": or_(low_col < p_low, eq),
        "sa": low_col > p_high,
        "eb": high_col < p_low,
        "ap": and_(
            high_col >= p_low - _ap_margin(p_low, p_high),
            low_col <= p_high + _ap_margin(p_low, p_high),
        ),
    }
    return result[prefix]


def _ap_margin(low: Any, high: Any) -> timedelta:
    return (high - low) / 10 if high > low else timedelta(0)


def _number_cond(prefix: str, col: Any, raw: str) -> ColumnElement[bool]:
    try:
        n = float(raw)
    except ValueError as exc:
        raise invalid(f"Invalid number '{raw}'") from exc
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    half = 0.5 * 10 ** (-decimals) - 1e-9
    eq = and_(col >= n - half, col <= n + half)
    result: dict[str, ColumnElement[bool]] = {
        "eq": eq,
        "ne": not_(eq),
        "gt": col > n,
        "lt": col < n,
        "ge": col >= n - half,
        "le": col <= n + half,
        "sa": col > n,
        "eb": col < n,
        "ap": and_(col >= n * 0.9, col <= n * 1.1),
    }
    return result[prefix]


def _token_cond(value: str, modifier: str | None) -> ColumnElement[bool]:
    if modifier == "text":
        return SI.text_norm.contains(fold(value), autoescape=True)
    if "|" in value:
        system, _, code = value.partition("|")
        conds: list[ColumnElement[bool]] = []
        if system:
            conds.append(SI.system == system)
        elif value.startswith("|"):
            conds.append(SI.system.is_(None))
        if code:
            conds.append(SI.code == code)
        return and_(*conds) if conds else SI.code.is_not(None)
    return SI.code == value


def _string_cond(value: str, modifier: str | None) -> ColumnElement[bool]:
    if modifier == "exact":
        return SI.text == value
    if modifier == "contains":
        return SI.text_norm.contains(fold(value), autoescape=True)
    return SI.text_norm.startswith(fold(value), autoescape=True)


def _reference_cond(value: str, modifier: str | None, param: Param) -> ColumnElement[bool]:
    rtype: str | None = modifier if modifier and modifier[:1].isupper() else None
    if "/" in value:
        sr = split_reference(value)
        if not sr:
            raise invalid(f"Invalid reference '{value}'")
        rtype, rid = sr
    else:
        rid = value
        if rtype is None and len(param.targets) == 1:
            rtype = param.targets[0]
    conds: list[ColumnElement[bool]] = [SI.ref_id == rid]
    if rtype:
        conds.append(SI.ref_type == rtype)
    return and_(*conds)


def _quantity_cond(value: str) -> ColumnElement[bool]:
    prefix, rest = _prefix(value)
    parts = rest.split("|")
    cond = _number_cond(prefix, SI.num, parts[0])
    conds = [cond]
    if len(parts) == 3:
        if parts[1]:
            conds.append(SI.system == parts[1])
        if parts[2]:
            conds.append(or_(SI.code == parts[2], SI.text == parts[2]))
    elif len(parts) == 2 and parts[1]:
        conds.append(or_(SI.code == parts[1], SI.text == parts[1]))
    return and_(*conds)


# --------------------------------------------------------------------------- engine


class SearchEngine:
    def __init__(self, *, lenient: bool = False) -> None:
        self.lenient = lenient

    def where(self, rtype: str, pairs: list[tuple[str, str]], R: Any) -> list[ColumnElement[bool]]:
        conds: list[ColumnElement[bool]] = [R.resource_type == rtype, R.deleted.is_(False)]
        for key, value in pairs:
            if key in CONTROL:
                continue
            cond = self._criterion(rtype, key, value, R)
            if cond is not None:
                conds.append(cond)
        return conds

    # ---- one criterion
    def _criterion(self, rtype: str, key: str, value: str, R: Any) -> ColumnElement[bool] | None:
        if key.startswith("_has:"):
            return self._has(rtype, key, value, R)
        name, _, modifier = key.partition(":")
        if "." in key:
            return self._chain(rtype, key, value, R)
        if name == "_id":
            return cast("ColumnElement[bool]", R.id.in_(split_values(value)))
        if name == "_lastUpdated":
            conds = []
            for v in split_values(value):
                prefix, rest = _prefix(v)
                conds.append(_date_cond(prefix, R.last_updated, R.last_updated, rest))
            return or_(*conds)
        if name in COMMON_PARAMS:
            return None
        param = params_for(rtype).get(name)
        if param is None:
            if self.lenient:
                return None
            raise invalid(f"Unknown search parameter '{name}' for {rtype}")
        owner = and_(SI.resource_type == R.resource_type, SI.resource_id == R.id, SI.param == name)
        if modifier == "missing":
            has = exists(select(1).where(owner))
            return not_(has) if value == "true" else has
        value_conds = [self._value_cond(param, v, modifier) for v in split_values(value)]
        sub = exists(select(1).where(owner, or_(*value_conds)))
        return not_(sub) if modifier == "not" else sub

    def _value_cond(self, param: Param, v: str, modifier: str | None) -> ColumnElement[bool]:
        t = param.type
        if t == "token":
            return _token_cond(v, modifier)
        if t == "string":
            return _string_cond(v, modifier)
        if t == "reference":
            return _reference_cond(v, modifier, param)
        if t == "date":
            prefix, rest = _prefix(v)
            return _date_cond(prefix, SI.date_low, SI.date_high, rest)
        if t == "quantity":
            return _quantity_cond(v)
        if t == "number":
            prefix, rest = _prefix(v)
            return _number_cond(prefix, SI.num, rest)
        raise invalid(f"Unsupported search parameter type {t}")

    def _chain(self, rtype: str, key: str, value: str, R: Any) -> ColumnElement[bool]:
        head, rest = key.split(".", 1)
        pname, _, tmod = head.partition(":")
        param = params_for(rtype).get(pname)
        if param is None or param.type != "reference":
            raise invalid(f"'{pname}' is not a reference parameter of {rtype} (chained search)")
        targets = [tmod] if tmod else list(param.targets)
        if not targets:
            raise invalid(
                f"Chained search on '{pname}' needs a type modifier, e.g. {pname}:Patient"
            )
        branches: list[ColumnElement[bool]] = []
        for t in targets:
            Rt = aliased(ResourceRow)
            sub = select(Rt.id).where(*self.where(t, [(rest, value)], Rt))
            branches.append(and_(SI.ref_type == t, SI.ref_id.in_(sub)))
        return exists(
            select(1).where(
                SI.resource_type == R.resource_type,
                SI.resource_id == R.id,
                SI.param == pname,
                or_(*branches),
            )
        )

    def _has(self, rtype: str, key: str, value: str, R: Any) -> ColumnElement[bool]:
        # _has:<Type>:<reference-param>:<criterion>
        try:
            _, other, refparam, crit = key.split(":", 3)
        except ValueError as exc:
            raise invalid("_has syntax: _has:<Type>:<param>:<criterion>=<value>") from exc
        p = params_for(other).get(refparam)
        if p is None or p.type != "reference":
            raise invalid(f"'{refparam}' is not a reference parameter of {other}")
        Ro = aliased(ResourceRow)
        sub = select(Ro.id).where(*self.where(other, [(crit, value)], Ro))
        return cast(
            "ColumnElement[bool]",
            R.id.in_(
                select(SI.ref_id).where(
                    SI.resource_type == other,
                    SI.param == refparam,
                    SI.ref_type == rtype,
                    SI.resource_id.in_(sub),
                )
            ),
        )


# ---------------------------------------------------------------------- request model


@dataclass
class SearchSpec:
    rtype: str
    pairs: list[tuple[str, str]]
    count: int
    offset: int = 0
    sort: list[tuple[str, bool]] = field(default_factory=list)  # (key, descending)
    include: list[str] = field(default_factory=list)
    revinclude: list[str] = field(default_factory=list)
    summary_count: bool = False
    total: str = "accurate"
    elements: list[str] = field(default_factory=list)


@dataclass
class SearchResult:
    matches: list[ResourceRow]
    includes: list[ResourceRow]
    total: int | None


def parse_spec(
    rtype: str, pairs: list[tuple[str, str]], *, default_count: int, max_count: int
) -> SearchSpec:
    def last(name: str) -> str | None:
        vals = [v for k, v in pairs if k == name]
        return vals[-1] if vals else None

    raw_count = last("_count")
    try:
        count = default_count if raw_count is None else int(raw_count)
        offset = int(last("_offset") or 0)
    except ValueError as exc:
        raise invalid("_count and _offset must be integers") from exc
    if count < 0 or offset < 0:
        raise invalid("_count and _offset must not be negative")
    spec = SearchSpec(rtype, pairs, min(count, max_count), offset)
    sort_raw = last("_sort")
    if sort_raw:
        for item in sort_raw.split(","):
            item = item.strip()
            if item:
                spec.sort.append((item.lstrip("-"), item.startswith("-")))
    spec.include = [v for k, v in pairs if k in ("_include", "_include:iterate")]
    spec.revinclude = [v for k, v in pairs if k in ("_revinclude", "_revinclude:iterate")]
    spec.summary_count = last("_summary") == "count"
    spec.total = last("_total") or "accurate"
    spec.elements = [e for e in (last("_elements") or "").split(",") if e]
    if spec.summary_count:
        spec.count = 0
    return spec


def _order_by(rtype: str, spec: SearchSpec, R: Any) -> list[Any]:
    cols: list[Any] = []
    params = params_for(rtype)
    for key, desc in spec.sort:
        if key == "_lastUpdated":
            col: Any = R.last_updated
        elif key == "_id":
            col = R.id
        elif key in params:
            p = params[key]
            attr = {
                "date": SI.date_low,
                "string": SI.text_norm,
                "token": SI.code,
                "quantity": SI.num,
                "number": SI.num,
                "reference": SI.ref_id,
            }.get(p.type)
            if attr is None:
                raise invalid(f"Cannot sort by '{key}'")
            agg = func.max if desc else func.min
            col = (
                select(agg(attr))
                .where(SI.resource_type == R.resource_type, SI.resource_id == R.id, SI.param == key)
                .correlate(R)
                .scalar_subquery()
            )
        else:
            raise invalid(f"Unknown sort parameter '{key}'")
        cols.append(col.desc() if desc else col.asc())
    if not cols:
        cols.append(R.last_updated.desc())
    cols.append(R.id.asc())
    return cols


def run_search(
    session: Session, spec: SearchSpec, restrict: Restrict, *, lenient: bool = False
) -> SearchResult:
    engine = SearchEngine(lenient=lenient)
    R = ResourceRow
    conds = engine.where(spec.rtype, spec.pairs, R) + restrict(spec.rtype, R)
    total: int | None = None
    if spec.total != "none" or spec.summary_count:
        total = session.scalar(select(func.count()).select_from(R).where(*conds)) or 0
    matches: list[ResourceRow] = []
    if spec.count > 0:
        stmt = (
            select(R)
            .where(*conds)
            .order_by(*_order_by(spec.rtype, spec, R))
            .limit(spec.count)
            .offset(spec.offset)
        )
        matches = list(session.scalars(stmt))
    includes = _includes(session, spec, matches, restrict)
    return SearchResult(matches, includes, total)


def _fetch(session: Session, keys: set[tuple[str, str]], restrict: Restrict) -> list[ResourceRow]:
    out: list[ResourceRow] = []
    R = ResourceRow
    by_type: dict[str, set[str]] = {}
    for t, i in keys:
        by_type.setdefault(t, set()).add(i)
    for t, ids in by_type.items():
        stmt = select(R).where(
            R.resource_type == t, R.id.in_(ids), R.deleted.is_(False), *restrict(t, R)
        )
        out.extend(session.scalars(stmt))
    return out


def _includes(
    session: Session, spec: SearchSpec, matches: list[ResourceRow], restrict: Restrict
) -> list[ResourceRow]:
    if not matches or not (spec.include or spec.revinclude):
        return []
    seen = {(m.resource_type, m.id) for m in matches}
    found: list[ResourceRow] = []
    frontier = list(matches)
    iterate = any(
        ":iterate" in k for k, _ in spec.pairs if k.startswith(("_include", "_revinclude"))
    )
    for _ in range(3 if iterate else 1):
        new_rows: list[ResourceRow] = []
        for inc in spec.include:
            parts = inc.split(":")
            src_type = parts[0]
            pname = parts[1] if len(parts) > 1 else "*"
            target = parts[2] if len(parts) > 2 else None
            ids = [r.id for r in frontier if src_type in ("*", r.resource_type)]
            if not ids:
                continue
            q = select(SI.ref_type, SI.ref_id).where(
                SI.resource_type == src_type if src_type != "*" else SI.resource_type.is_not(None),
                SI.resource_id.in_(ids),
                SI.ref_id.is_not(None),
            )
            if pname != "*":
                q = q.where(SI.param == pname)
            if target:
                q = q.where(SI.ref_type == target)
            keys = {(t, i) for t, i in session.execute(q) if t and i and (t, i) not in seen}
            new_rows += _fetch(session, keys, restrict)
        for rev in spec.revinclude:
            parts = rev.split(":")
            src_type, pname = parts[0], parts[1] if len(parts) > 1 else "*"
            frontier_ids = [(r.resource_type, r.id) for r in frontier]
            if not frontier_ids:
                continue
            q2 = select(SI.resource_type, SI.resource_id).where(
                SI.resource_type == src_type, tuple_(SI.ref_type, SI.ref_id).in_(frontier_ids)
            )
            if pname != "*":
                q2 = q2.where(SI.param == pname)
            keys = {(t, i) for t, i in session.execute(q2) if t and i and (t, i) not in seen}
            new_rows += _fetch(session, keys, restrict)
        new_rows = [r for r in new_rows if (r.resource_type, r.id) not in seen]
        for r in new_rows:
            seen.add((r.resource_type, r.id))
        found += new_rows
        frontier = new_rows
        if not frontier or len(found) > 1000:
            break
    return found


__all__ = [
    "FhirError",
    "SearchEngine",
    "SearchResult",
    "SearchSpec",
    "parse_spec",
    "run_search",
    "split_values",
]
