"""Request plumbing: authentication, unit of work, audit, response helpers."""

from __future__ import annotations

import json
from collections.abc import Callable
from email.utils import format_datetime
from typing import Any, TypeVar

from fastapi import Request, Response
from sqlalchemy.orm import Session

from fhir_ehr.config import Settings
from fhir_ehr.fhir.errors import FhirError, invalid, unauthorized
from fhir_ehr.fhir.store import Store, Stored
from fhir_ehr.security.audit import Auditor, Touched
from fhir_ehr.security.policy import AccessPolicy
from fhir_ehr.security.principal import Principal
from fhir_ehr.security.scopes import parse_scopes
from fhir_ehr.security.tokens import verify_token
from fhir_ehr.service import Ctx, FhirService

FHIR_JSON = "application/fhir+json; charset=utf-8"
T = TypeVar("T")


def fhir_response(
    body: dict[str, Any] | None, status: int = 200, headers: dict[str, str] | None = None
) -> Response:
    content = b"" if body is None else json.dumps(body, ensure_ascii=False).encode()
    resp = Response(
        content=content, status_code=status, media_type=None if body is None else FHIR_JSON
    )
    for k, v in (headers or {}).items():
        resp.headers[k] = v
    return resp


def resource_headers(s: Stored) -> dict[str, str]:
    return {
        "ETag": s.etag,
        "Last-Modified": format_datetime(
            s.last_updated.replace(tzinfo=__import__("datetime").timezone.utc), usegmt=True
        ),
    }


async def json_body(request: Request) -> Any:
    raw = await request.body()
    if not raw:
        raise invalid("Request body is empty")
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise invalid(f"Request body is not valid JSON: {exc}") from exc


def get_principal(request: Request) -> Principal:
    settings: Settings = request.app.state.settings
    ip = request.client.host if request.client else None
    if settings.auth_mode == "disabled":
        p = Principal(
            "dev-anonymous",
            frozenset({"system", "clinician"}),
            parse_scopes("system/*.cruds user/*.cruds"),
            client_ip=ip,
        )
    else:
        auth = request.headers.get("authorization", "")
        scheme, _, token = auth.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise unauthorized("A Bearer access token is required")
        p = verify_token(settings, token.strip(), request.app.state.key_resolver)
        p.client_ip = ip
    glass = request.headers.get("x-break-glass")
    if glass:
        p.break_glass_reason = glass.strip()[:200]
    return p


def operate(
    request: Request,
    principal: Principal,
    interaction: str,
    rtype: str | None,
    fn: Callable[[FhirService], T],
    *,
    query: str | None = None,
    target: tuple[str, str] | None = None,
) -> T:
    """Run ``fn`` in one transaction; the success audit event is written in that same
    transaction (no data access without an audit record), failures are audited separately."""
    app = request.app
    settings: Settings = app.state.settings
    auditor: Auditor = app.state.auditor
    session: Session = app.state.session_factory()
    try:
        store = Store(session, settings)
        policy = AccessPolicy(session, settings, principal)
        ctx = Ctx(session, settings, principal, store, policy)
        result = fn(FhirService(ctx))
        auditor.record(
            session,
            principal,
            interaction=interaction,
            rtype=rtype,
            touched=ctx.touched,
            query=query,
            break_glass=policy.break_glass_used,
        )
        session.commit()
        return result
    except Exception as exc:
        session.rollback()
        if isinstance(exc, FhirError) and exc.status != 401:
            _audit_failure(app, principal, interaction, rtype, query, target, exc)
        raise
    finally:
        session.close()


def _audit_failure(
    app: Any,
    principal: Principal,
    interaction: str,
    rtype: str | None,
    query: str | None,
    target: tuple[str, str] | None,
    exc: FhirError,
) -> None:
    s2: Session = app.state.session_factory()
    try:
        touched = [Touched(target[0], target[1], None)] if target else []
        app.state.auditor.record(
            s2,
            principal,
            interaction=interaction,
            rtype=rtype,
            touched=touched,
            query=query,
            outcome="4" if exc.status < 500 else "8",
            outcome_desc=f"{exc.status} {exc.code}",
        )
        s2.commit()
    except Exception:
        s2.rollback()
    finally:
        s2.close()
