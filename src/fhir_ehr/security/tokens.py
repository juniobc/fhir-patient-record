"""JWT issue/verify.

* ``builtin`` mode: HS256 tokens issued by the demo authorisation server (``/auth/token``).
* ``oidc`` mode: tokens issued by an external OpenID Connect provider, verified against
  its JWKS (RS256/ES256). A ``key_resolver`` can be injected for tests.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from typing import Any

import jwt

from fhir_ehr.config import Settings
from fhir_ehr.fhir.errors import FhirError, unauthorized
from fhir_ehr.security.principal import Principal
from fhir_ehr.security.scopes import parse_scopes

KeyResolver = Callable[[str], Any]


def issue_token(
    settings: Settings,
    *,
    subject: str,
    roles: list[str],
    scope: str,
    patient: str | None = None,
    practitioner: str | None = None,
    organization: str | None = None,
) -> tuple[str, int]:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "sub": subject,
        "iat": now,
        "nbf": now,
        "exp": now + settings.token_ttl_seconds,
        "jti": uuid.uuid4().hex,
        "scope": scope,
        "roles": roles,
    }
    if patient:
        claims["patient"] = patient
    if practitioner:
        claims["practitioner"] = practitioner
    if organization:
        claims["organization"] = organization
    token = jwt.encode(claims, settings.jwt_secret.get_secret_value(), algorithm="HS256")
    return token, settings.token_ttl_seconds


def make_jwks_resolver(jwks_url: str) -> KeyResolver:
    client = jwt.PyJWKClient(jwks_url, cache_keys=True)

    def resolve(token: str) -> Any:
        return client.get_signing_key_from_jwt(token).key

    return resolve


def verify_token(
    settings: Settings, token: str, key_resolver: KeyResolver | None = None
) -> Principal:
    try:
        if settings.auth_mode == "oidc":
            if key_resolver is None:
                raise unauthorized("OIDC is not configured")
            key = key_resolver(token)
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256", "ES256", "PS256"],
                audience=settings.jwt_audience,
                issuer=settings.oidc_issuer or settings.jwt_issuer,
                options={"require": ["exp", "iat", "sub"]},
            )
        else:
            claims = jwt.decode(
                token,
                settings.jwt_secret.get_secret_value(),
                algorithms=["HS256"],
                audience=settings.jwt_audience,
                issuer=settings.jwt_issuer,
                options={"require": ["exp", "iat", "sub"]},
            )
    except FhirError:
        raise
    except jwt.PyJWTError as exc:
        raise unauthorized(f"Invalid access token: {exc.__class__.__name__}") from exc
    scope = claims.get("scope") or claims.get("scp") or ""
    if isinstance(scope, list):
        scope = " ".join(scope)
    roles = claims.get("roles") or []
    return Principal(
        subject=str(claims["sub"]),
        roles=frozenset(str(r) for r in roles),
        scopes=parse_scopes(str(scope)),
        patient_id=claims.get("patient"),
        practitioner_id=claims.get("practitioner"),
        organization_id=claims.get("organization"),
        claims=claims,
    )
