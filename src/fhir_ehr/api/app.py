"""Application factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from fhir_ehr import __version__
from fhir_ehr.api.deps import fhir_response
from fhir_ehr.api.routes import router
from fhir_ehr.assistant.routes import router as assistant_router
from fhir_ehr.config import Settings, get_settings
from fhir_ehr.db import create_schema, make_engine, make_session_factory
from fhir_ehr.fhir.errors import FhirError
from fhir_ehr.security.audit import Auditor
from fhir_ehr.security.tokens import KeyResolver, make_jwks_resolver

log = logging.getLogger("fhir_ehr")

DESCRIPTION = """
FHIR R4 patient record server. **Synthetic data only - not for clinical use.**

Authenticate with a Bearer token (see `/auth/token` in development).
Responses are `application/fhir+json`; errors are `OperationOutcome`.
"""


def create_app(
    settings: Settings | None = None,
    *,
    key_resolver: KeyResolver | None = None,
    create_tables: bool = False,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if create_tables or settings.auto_create_schema:
            create_schema(app.state.engine)
        yield
        app.state.engine.dispose()

    app = FastAPI(
        title="fhir-patient-record",
        version=__version__,
        description=DESCRIPTION,
        lifespan=lifespan,
        license_info={"name": "MIT"},
    )
    engine = make_engine(settings.database_url)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.auditor = Auditor(settings)
    if key_resolver is None and settings.auth_mode == "oidc" and settings.oidc_jwks_url:
        key_resolver = make_jwks_resolver(settings.oidc_jwks_url)
    app.state.key_resolver = key_resolver
    if settings.auth_mode == "disabled":
        log.warning("AUTH DISABLED: every request is treated as a privileged user. Dev only!")

    @app.exception_handler(FhirError)
    async def _fhir_error(_: Request, exc: FhirError) -> Response:
        return fhir_response(exc.outcome(), exc.status, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> Response:
        first = exc.errors()[0]
        loc = ".".join(str(x) for x in first["loc"])
        return fhir_response(FhirError(400, "invalid", f"{first['msg']} ({loc})").outcome(), 400)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> Response:
        code = {404: "not-found", 405: "not-supported"}.get(exc.status_code, "processing")
        return fhir_response(
            FhirError(exc.status_code, code, str(exc.detail)).outcome(), exc.status_code
        )

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception) -> Response:
        log.exception("unhandled error", exc_info=exc)
        return fhir_response(FhirError(500, "exception", "Internal server error").outcome(), 500)

    @app.middleware("http")
    async def _headers(request: Request, call_next: Any) -> Response:
        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    app.include_router(assistant_router)  # before the generic /{type} routes
    app.include_router(router)
    return app


def app_factory() -> FastAPI:
    """Entry point for ``uvicorn fhir_ehr.api.app:app_factory --factory``."""
    return create_app()
